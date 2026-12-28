"""Robot Execution Agent (V6.1).

Non sa QUALE robot comanda: passa i waypoint a un "backend", UNO ALLA VOLTA.
Ultima barriera di sicurezza:
  - accetta solo un piano dell'Orchestrator, approvato e identico (gettone SHA-1);
  - PRIMA di ogni passo chiede al Safety Controller: stop? watchdog? tracking vicino alla persona?
  - DOPO ogni passo controlla il timeout;
  - a qualunque problema: stop del backend e blocco.
V1-V6: backend dry-run. V8 MuJoCo, V9 Cyberwave, V10 LeRobot.
"""
from __future__ import annotations

from agents.base import BaseAgent
from backends.base import RobotBackend
from protocols.messages import Message


class ExecutionAgent(BaseAgent):
    name = "execution"
    title = "Robot Execution Agent"

    def __init__(self, backend: RobotBackend, safety=None, **kw):
        super().__init__(**kw)
        self.backend = backend
        self.safety = safety
        self.monitor = None        # V9: StopMonitor (tastiera / voce) attivo SOLO mentre il braccio si muove

    def on_sync_scene(self, msg: Message) -> Message:
        """V11.1: il gemello mette i bicchieri dove li vede la camera (solo backend con una scena)."""
        place = getattr(self.backend, "place_cups", None)
        if place is None:
            r = {"ok": True, "note": f"{getattr(self.backend, 'name', '?')}: no scene to sync"}
        else:
            r = place(msg.payload["glass_m"], msg.payload.get("others_m", []), msg.payload.get("others"))
            if not r.get("ok"):
                return msg.reply("scene_synced", ok=False, error=r.get("error", "scene sync failed"))
            self.say(f"Digital twin synced with the camera: {r['placed']} cups placed, {r['moved_away']} moved away."
                     + "".join(f" | {d.get('corpo', '?')} = {d.get('contenuto')}"
                               + (f" {d['liquido_mm']} mm" if d.get("liquido_mm") else "")
                               + (" (blu)" if d.get("bicchiere") else "") for d in r.get("dressed", [])))
        # V11.2: livello dell'acqua STIMATO dalla camera, solo qui (HOME, pinza vuota), mai durante la presa
        frac = msg.payload.get("level_frac")
        water = getattr(self.backend, "water", None)
        if frac is not None and water is not None:
            if getattr(self.backend, "holding", False):
                return msg.reply("scene_synced", ok=False, error="water level sync refused: holding the glass")
            r["water_level_m"] = round(water.set_fraction(frac), 4)
            r["water_level_source"] = "stimato_spill"
            if hasattr(self.backend, "_update_water"):
                self.backend._update_water()
            self.say(f"Simulated water level set from the camera: {frac * 100:.0f}% -> {r['water_level_m'] * 1000:.0f} mm "
                     f"(estimated).")
        tbl = msg.payload.get("table")
        if tbl and hasattr(self.backend, "show_table"):
            self.backend.show_table(tbl)
        if tbl and tbl.get("overlay") and hasattr(self.backend, "set_overlay"):
            self.backend.set_overlay(tbl["overlay"])                       # V11.4: solo visualizzazione
        return msg.reply("scene_synced", r)

    def on_plan_distances(self, msg: Message) -> Message:
        """V11.2: distanze robot-ostacoli per ogni waypoint del piano (solo backend con gemello)."""
        f = getattr(self.backend, "plan_distances", None)
        if f is None:
            return msg.reply("plan_distances", {"distances": None})
        return msg.reply("plan_distances", {"distances": f(msg.payload["waypoints"])})

    def on_execute(self, msg: Message) -> Message:
        if self.safety is None:
            return msg.reply("execution_result", ok=False, error="no safety controller: refusing to move")
        waypoints = msg.payload.get("waypoints", [])
        clock = getattr(self.backend, "clock", None)      # MuJoCo: tempo simulato; robot vero: orologio reale
        ok, why = self.safety.verify(waypoints, msg.payload.get("safety_token"), sender=msg.sender,
                                     exec_clock=clock)
        if not ok:
            return msg.reply("execution_result", ok=False, error=why)
        water = getattr(self.backend, "water", None)
        if water is not None and any(w.get("sip") for w in waypoints):
            water.new_task()              # V9.1: i sorsi si contano per ogni bevuta
        if getattr(self.backend, "stopped", False) and hasattr(self.backend, "rearm"):
            self.backend.rearm()          # V9.1: piano nuovo, approvato, dopo "riprendi" (verify è già passato)
        self.say(f"Executing task in {self.backend.label}.")
        if hasattr(self.backend, "before_execute"):          # V11.5: controlli del cloud PRIMA di muovere
            ok, why = self.backend.before_execute(waypoints)
            if not ok:
                return msg.reply("execution_result", {"executed": [], "stopped_at": None}, ok=False, error=why)
        if self.monitor is not None:
            self.monitor.start(self.backend)
        try:
            return self._run(msg, waypoints, clock)
        finally:
            if self.monitor is not None:
                self.monitor.stop()

    def _run(self, msg: Message, waypoints: list, clock) -> Message:
        done = []
        for wp in waypoints:
            ok, why = self.safety.step_ok(wp)
            if ok:
                tick = clock or self.safety.clock
                t0 = tick()
                res = self.backend.run_step(wp)
                if not res.get("ok"):
                    ok, why = False, res.get("error", "backend error")
                    self.safety.estop(f"backend error: {why}")
                else:
                    ok, why = self.safety.step_finished(wp, tick() - t0)
            if not ok:
                self.backend.stop()
                t = self.monitor.triggered if self.monitor is not None else None
                if t is not None:              # V9: fermato dalla persona mentre si muoveva
                    why = f"stopped during motion by {t['source']} at step {wp['name']}"
                return msg.reply("execution_result", {"executed": done, "stopped_at": wp["name"],
                                                      "stop": getattr(self.backend, "stop_info", None)},
                                 ok=False, error=why)
            done.append(wp["name"])
        out = {"ok": True, "executed": done, "backend": self.backend.name}
        if hasattr(self.backend, "drink_summary"):
            out["drink"] = self.backend.drink_summary()       # V8.1: quanta acqua è arrivata davvero
        return msg.reply("execution_result", out)

    def on_stop(self, msg: Message) -> Message:
        self.backend.stop()          # lo stop è sempre permesso, da chiunque
        return msg.reply("stopped", {"backend": self.backend.name})
