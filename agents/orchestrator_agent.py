"""Orchestrator Agent (V6.1: con Safety Controller indipendente).

Ogni compito e ogni movimento passano dal Safety Controller (safety/safety_controller.py):
  - stop (anche parole simili) -> blocco finché la persona dice "riprendi";
  - coordinate valide, bocca calibrata per il robot vero;
  - piano dentro limiti di spazio, giunti e velocità -> gettone di approvazione;
  - collisioni controllate dal backend (se le supporta);
  - CONFERMA della persona ("sì") prima di muovere, entro un tempo massimo;
  - durante il movimento: watchdog, timeout, tracking della bocca (nell'Execution Agent).
Se un passo fallisce: ferma il robot e informa l'utente (mai continuare "alla cieca").
V11.1: con la camera UGREEN il bicchiere arriva dalla camera vera (trasformazione SIMULATA tavolo->base):
  - R17: trasformazione "simulata" solo con dry_run / mujoco, mai con un robot fisico;
  - il gemello MuJoCo mette i bicchieri dove li vede la camera (sync_scene) PRIMA di pianificare;
  - più candidati -> chiede il numero; al "sì" ricontrolla che il bicchiere non sia stato tolto o spostato.
"""
from __future__ import annotations

import uuid

from agents.base import BaseAgent
from protocols.messages import Message
from safety.safety_controller import (SafetyController, is_explicit_request, is_no, is_recover, is_resume,
                                      is_stop, is_yes)


class OrchestratorAgent(BaseAgent):
    name = "orchestrator"
    title = "Orchestrator Agent"

    def __init__(self, safety: SafetyController | None = None, **kw):
        super().__init__(**kw)
        self.safety = safety or SafetyController()
        self.pending: dict | None = None      # piano approvato che aspetta il "sì" della persona
        self.last_glass = None                # V9.1: dove era il bicchiere (per rimetterlo a posto)
        self.stage = "senza_persona"          # V10 R16: stadio delle prove sul robot vero
        self.cycles_log = None                # V10: file dove si registrano i cicli sul robot vero
        self.last_mouth = None
        self.selected_cup = None              # V11.1: bicchiere scelto dalla camera (per VisionWatch)
        self.water_level_m = None             # V11.2: livello STIMATO dalla camera (sincronizzato nel gemello)
        self.adaptive_cfg: dict = {}          # V11.2: Adaptive Speed Control (config "adaptive_speed")
        self.last_adaptive = None

    def ask(self, receiver: str, intent: str, payload: dict, task_id: str) -> Message:
        return self.bus.send(Message(self.name, receiver, intent, payload, task_id))

    # ---------------- ingresso con regole fisse (senza LLM) ----------------
    def on_user_input(self, msg: Message) -> Message:
        task_id = uuid.uuid4().hex[:8]
        text = msg.payload.get("text", "")
        lang = msg.payload.get("lang")
        if is_stop(text) or is_resume(text) or (self.pending and (is_yes(text) or is_no(text))):
            from agents.conversation_agent import guess_lang, match
            lang = lang or guess_lang(text, match(text)[1], "it")
        if is_stop(text):                          # PRIMA di tutto, anche di capire la frase
            task, report = "stop", self.do_stop(task_id)
        elif is_resume(text):
            task, report = "resume", self.do_resume()
        elif is_recover(text):                     # V9.1: "torna a casa"
            from agents.conversation_agent import guess_lang, match
            lang = lang or guess_lang(text, match(text)[1], "it")
            task, report = "recover", self.run_recover(task_id)
        elif self.pending and is_yes(text):
            task, report = self.pending.get("kind", "drink_water"), self.do_confirm()
        elif self.pending and is_no(text):
            task, report = "cancel", self.do_cancel()
        elif self._choice_id(text) is not None:          # V11.1: "il numero 3" dopo "quale bicchiere?"
            from agents.conversation_agent import guess_lang, match
            lang = lang or guess_lang(text, match(text)[1], "it")
            ch = self.bus.agents["perception"].awaiting_choice
            task, report = "drink_water", self.run_drink(task_id, explicit=True, cup_id=self._choice_id(text),
                                                         drink=ch.get("drink"))
        else:
            req = self.ask("conversation", "user_text", {"text": text, "lang": lang}, task_id)
            task = req.payload.get("task")
            if task == "drink_water":
                report = self.run_drink(task_id, explicit=True, text=text)   # c'è una parola chiave d'acqua
            else:
                return msg.reply("task_report", {"task_id": task_id, "status": "ignored", "task": task})
        self.ask("conversation", "final_report", {**report, "lang": lang}, task_id)
        return msg.reply("task_report", {"task_id": task_id, "task": task, **report})

    # ---------------- ingresso dal cervello LLM ----------------
    def on_start_task(self, msg: Message) -> Message:
        """Chiamato dagli strumenti dell'LLM. Le regole di sicurezza sono le STESSE.
        L'LLM NON può confermare, sbloccare o eseguire: solo chiedere di preparare un piano."""
        task_id = uuid.uuid4().hex[:8]
        task = msg.payload.get("task")
        if task == "drink_water":
            report = self.run_drink(task_id, explicit=bool(msg.payload.get("explicit")))
        elif task == "stop":
            report = self.do_stop(task_id)
        else:
            report = {"status": "failed", "step": "orchestrator", "reason": f"unknown task '{task}'"}
        return msg.reply("task_report", {"task_id": task_id, "task": task, **report})

    def on_resume(self, msg: Message) -> Message:
        """Solo da una frase della PERSONA o dalla tastiera, mai da uno strumento LLM."""
        return msg.reply("task_report", {"task": "resume", **self.do_resume()})

    def on_confirm(self, msg: Message) -> Message:
        """Solo da un "sì" della PERSONA (il cervello lo riconosce senza LLM)."""
        return msg.reply("task_report", {"task": "drink_water", **self.do_confirm()})

    def on_cancel(self, msg: Message) -> Message:
        return msg.reply("task_report", {"task": "cancel", **self.do_cancel()})

    # ---------------- azioni ----------------
    def do_stop(self, task_id: str) -> dict:
        self.pending = None
        self.safety.estop("stop requested by the person")
        self.ask("execution", "stop", {}, task_id)
        return {"status": "stopped"}

    def do_resume(self) -> dict:
        self.safety.reset()
        self.say("Safety lock released.")
        return {"status": "resumed"}

    def do_cancel(self) -> dict:
        self.pending = None
        self.safety._log("R9_confirmation", False, "cancelled by the person")
        return {"status": "cancelled"}

    # ---------------- compito: 1) preparazione e controlli ----------------
    def _choice_id(self, text: str):
        perc = self.bus.agents.get("perception")
        if perc is None or not getattr(perc, "awaiting_choice", None):
            return None
        from vision.cup_selector import scegli_id
        return scegli_id(text)

    def run_drink(self, task_id: str, explicit: bool = False, text: str = "", cup_id=None, drink=None) -> dict:
        ok, why = self.safety.task_allowed(explicit)
        if not ok:
            return self._fail(task_id, "safety", why)
        ok, why = self.safety.check_start_pose(self.bus.agents["execution"].backend)   # R15
        if not ok:
            return self._fail(task_id, "safety", why)
        self.say("Starting drinking task.")

        req = {"object": "glass", "text": text}
        if cup_id is not None:
            req["cup_id"] = cup_id
        if drink is not None:
            req["drink"] = drink
        glass = self.ask("perception", "find_object", req, task_id)
        if not glass.ok:
            if glass.payload.get("needs_choice"):          # V11.1: più bicchieri possibili
                self.say(f"Which cup? candidates {glass.payload['candidates']}")
                return {"status": "needs_choice", "candidates": glass.payload["candidates"], "reason": glass.error}
            return self._fail(task_id, "perception", glass.error)
        ok, why = self.safety.check_target("glass", glass.payload.get("position_m"))
        if not ok:
            return self._fail(task_id, "safety", why)
        backend = self.bus.agents["execution"].backend
        if glass.payload.get("transform") is not None:     # V11.1: posizione dalla camera vera
            ok, why = self.safety.check_vision_transform(glass.payload["transform"], backend.name)   # R17
            if not ok:
                return self._fail(task_id, "safety", why)
            sync = self.ask("execution", "sync_scene", {"glass_m": glass.payload["position_m"],
                                                        "others_m": [o["position_m"] for o in glass.payload.get("other_cups", [])],
                                                        "others": glass.payload.get("other_cups", []),   # V11.3
                                                        "level_frac": glass.payload.get("level_frac"),
                                                        "table": glass.payload.get("table")},
                            task_id)
            if not sync.ok:
                return self._fail(task_id, "execution", sync.error)
            self.selected_cup = {**glass.payload["cup"], "position_m": glass.payload["position_m"]}
            self.water_level_m = sync.payload.get("water_level_m")          # V11.2 (stimato)

        self.last_glass = glass.payload["position_m"]
        mouth = self.ask("human_tracking", "find_mouth", {}, task_id)
        if not mouth.ok:
            return self._fail(task_id, "human_tracking", mouth.error)
        self.last_mouth = mouth.payload.get("position_m")
        backend = self.bus.agents["execution"].backend
        ok, why = self.safety.check_mouth(mouth.payload, backend.name)
        if not ok:
            return self._fail(task_id, "safety" if "invalid" in why else "human_tracking", why)
        ok, why = self.safety.check_stage(backend, mouth.payload, self.stage, self.cycles_log)   # R16
        if not ok:
            return self._fail(task_id, "safety", why)

        req_plan = {"glass_m": glass.payload["position_m"], "mouth_m": mouth.payload["position_m"]}
        if glass.payload.get("transform") is not None and getattr(self, "water_level_m", None) is not None:
            req_plan["water_level_m"] = self.water_level_m                     # V11.2: sorsi dal livello stimato
            req_plan["max_tilt_deg"] = self.safety.max_tilt                    # mai oltre R12
        plan = self.ask("motion", "plan_drink", req_plan, task_id)
        if not plan.ok:
            return self._fail(task_id, "motion", plan.error)

        waypoints = plan.payload["waypoints"]
        self.last_adaptive = None
        if self.adaptive_cfg.get("enabled", False):       # V11.2: rallenta vicino a bicchiere, bocca, ostacoli
            from motion.adaptive_speed import adapt
            dists = self.ask("execution", "plan_distances", {"waypoints": waypoints}, task_id).payload.get("distances")
            self.last_adaptive = adapt(waypoints, glass.payload["position_m"], mouth.payload["position_m"],
                                       dists, self.adaptive_cfg)
        ok, why, token = self.safety.check_plan(waypoints)    # il Safety Controller controlla il piano ADATTATO
        if not ok:
            return self._fail(task_id, "safety", why)
        ok, why = self.safety.check_collisions(backend, waypoints)
        if not ok:
            return self._fail(task_id, "safety", why)

        self.pending = {"task_id": task_id, "waypoints": waypoints, "token": token,
                        "created": self.safety.clock(), "cup": self.selected_cup if glass.payload.get("transform") else None}
        if self.safety.require_confirmation:
            self.say("Plan approved by safety: waiting for the person's confirmation.")
            out = {"status": "awaiting_confirmation", "steps": len(waypoints)}
            if plan.payload.get("sips_deg"):                                 # V11.4.2: quanti sorsi davvero
                out["sips_planned"] = len(plan.payload["sips_deg"])
                out["sips_deg"] = plan.payload["sips_deg"]
                if plan.payload.get("sips_reduced"):
                    out["sips_reduced"] = True
                    out["sip_note"] = plan.payload.get("sip_note")
            if self.pending["cup"]:
                out["cup"] = self.pending["cup"]
            return out
        return self.do_confirm()

    # ---------------- V9.1: ritorno sicuro ----------------
    def run_recover(self, task_id: str) -> dict:
        self.last_adaptive = None                          # V11.3: niente riepilogo vecchio dopo "torna a casa"
        self.selected_cup = None                           # V11.1: il ritorno sicuro non dipende dalla camera
        if self.safety.latched:
            self.safety._log("R1_latched", False, "recover refused")
            return self._fail(task_id, "safety", "emergency stop active: say 'riprendi' first")
        backend = self.bus.agents["execution"].backend
        if not hasattr(backend, "state") or backend.at_home():
            return {"status": "already_home"}
        self.say("Safe return requested.")
        plan = self.ask("motion", "plan_recover", {"state": backend.state(), "place_m": self.last_glass,
                                                   "mouth_m": self.last_mouth}, task_id)
        if not plan.ok:
            return self._fail(task_id, "motion", plan.error)
        waypoints = plan.payload["waypoints"]
        ok, why, token = self.safety.check_plan(waypoints)
        if not ok:
            return self._fail(task_id, "safety", why)
        ok, why = self.safety.check_collisions(backend, waypoints)
        if not ok:
            return self._fail(task_id, "safety", why)
        self.pending = {"task_id": task_id, "waypoints": waypoints, "token": token, "kind": "recover",
                        "created": self.safety.clock()}
        if self.safety.require_confirmation:
            self.say("Safe return approved by safety: waiting for the person's confirmation.")
            return {"status": "awaiting_confirmation", "steps": len(waypoints), "kind": "recover"}
        return self.do_confirm()

    # ---------------- compito: 2) esecuzione dopo il "sì" ----------------
    def do_confirm(self) -> dict:
        p, self.pending = self.pending, None
        if p is None:
            return {"status": "failed", "step": "safety", "reason": "nothing to confirm"}
        task_id = p["task_id"]
        ok, why = self.safety.confirmation_valid(p["created"])
        if not ok:
            return self._fail(task_id, "safety", why)
        if p.get("cup"):                                   # V11.1: il bicchiere è ancora lì, fermo?
            v = self.ask("perception", "verify_cup", {"id": p["cup"]["id"], "contenuto": p["cup"].get("contenuto"),
                                                       "position_m": p["cup"]["position_m"]}, task_id)
            if not v.ok:
                self.selected_cup = None
                return self._fail(task_id, "perception", v.error)
        run = self.ask("execution", "execute", {"waypoints": p["waypoints"], "safety_token": p["token"]}, task_id)
        self.selected_cup = None                           # V11.1: VisionWatch serve solo durante questo movimento
        if not run.ok:
            self.ask("execution", "stop", {}, task_id)
            return self._fail(task_id, "execution", run.error)
        if p.get("kind") == "recover":
            self.ask("digital_twin", "update_state", {"state": {"pose": "home", "gripper": "open", "holding": None}},
                     task_id)
            return {"status": "done", "steps": len(p["waypoints"]), "kind": "recover"}
        self.safety.task_done()
        twin = self.bus.agents["digital_twin"].state
        self.ask("digital_twin", "update_state",
                 {"state": {"pose": "home", "gripper": "open", "holding": None,
                            "tasks_done": twin["tasks_done"] + 1}}, task_id)
        out = {"status": "done", "steps": len(p["waypoints"])}
        self._log_real_cycle(True)
        drink = run.payload.get("drink")
        if drink is not None:                     # V8.1: conta solo i sorsi in cui l'acqua è arrivata al labbro
            out.update(sips=drink["sips_reached_lip"], ml=drink["ml"], sips_tried=drink["sips_done"])
        return out

    def _log_real_cycle(self, ok: bool) -> None:
        """V10: ogni ciclo di bevuta sul robot VERO (non finto) viene scritto nel registro (serve a R16)."""
        b = self.bus.agents["execution"].backend
        if self.cycles_log is None or b.name != "lerobot" or getattr(b, "fake", False) or not getattr(b, "move", False):
            return
        import json as _j
        import time as _t
        from pathlib import Path as _P
        _P(self.cycles_log).parent.mkdir(parents=True, exist_ok=True)
        with open(self.cycles_log, "a") as f:
            f.write(_j.dumps({"t": _t.strftime("%Y-%m-%d %H:%M:%S"), "stage": self.stage, "ok": ok}) + "\n")

    def _fail(self, task_id: str, step: str, reason: str) -> dict:
        self.say(f"Task aborted at step '{step}': {reason}")
        return {"status": "failed", "step": step, "reason": reason}
