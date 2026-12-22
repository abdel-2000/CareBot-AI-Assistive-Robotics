"""Cervello LLM di CareBot (V5): Google ADK + modello locale con Ollama.

L'LLM CAPISCE e DECIDE quale strumento usare. NON muove mai il robot direttamente:
l'unico strumento che fa partire un movimento è start_drinking_task(), che passa
dall'Orchestrator con TUTTE le regole di sicurezza (acqua trovata, bocca stabile,
distanza, calibrazione). Se Ollama non risponde, CareBot usa le regole fisse (V1-V4).
"""
from __future__ import annotations

import asyncio
import json
import re
import logging
import math
import os
import uuid
import warnings

from protocols.messages import Message

APP = "carebot"
USER = "persona"

INSTRUCTION = """Sei CareBot, il cervello di un braccio robotico SO-101 che aiuta una persona a bere.
Parli con la persona: sii gentile, breve (massimo 2 frasi) e rispondi SEMPRE nella lingua indicata
in [lingua: xx] (it = italiano, en = inglese, fr = francese, ar = arabo).

Strumenti:
- start_drinking_task: porta il bicchiere d'acqua alla persona. Usalo SOLO quando la persona chiede
  chiaramente di bere o dice di avere sete, anche con parole diverse ("ho la bocca secca").
- stop_robot: ferma subito il robot. Usalo se la persona dice basta, stop, aspetta, fermati.
- look_at_table: dice quali bicchieri vede la camera. Usalo per domande sul tavolo o sui bicchieri.
- check_person: dice se la bocca della persona è vista, aperta e a che distanza. Usalo per domande sulla persona.
- get_robot_state: stato del robot.

Regole:
- Non inventare MAI risultati: di' solo quello che gli strumenti restituiscono.
- Se uno strumento restituisce status "failed", spiega il motivo con parole semplici e proponi cosa fare
  (per esempio avvicinarsi o guardare la camera). Non riprovare da solo.
- Se la persona chiacchiera e basta, rispondi senza usare strumenti.
- Il robot porta solo ACQUA: mai vino o succo.
- Quando start_drinking_task restituisce "done", il compito è FINITO: non offrire di nuovo l'acqua.
- Se start_drinking_task restituisce "awaiting_confirmation", chiedi alla persona di confermare con "sì".
- Non dire MAI che stai portando o preparando l'acqua se non hai chiamato start_drinking_task.
/no_think"""


class CareBotTools:
    """Strumenti per l'LLM: ognuno manda un messaggio sul bus agli agenti."""

    def __init__(self, bus):
        self.bus = bus
        self.calls: list[str] = []
        self.explicit = False   # la frase della persona chiede ESPLICITAMENTE acqua (per il cooldown)

    def _send(self, receiver: str, intent: str, payload: dict | None = None) -> Message:
        return self.bus.send(Message("brain", receiver, intent, payload or {}, uuid.uuid4().hex[:8]))

    def start_drinking_task(self) -> dict:
        """Porta il bicchiere d'acqua alla persona (con tutti i controlli di sicurezza)."""
        self.calls.append("start_drinking_task")
        r = self._send("orchestrator", "start_task", {"task": "drink_water", "explicit": self.explicit})
        p = r.payload
        return {"status": p.get("status"), "failed_step": p.get("step"), "reason": p.get("reason"),
                "sips": p.get("sips", 0), "sips_tried": p.get("sips_tried", 0), "ml": p.get("ml")}

    def stop_robot(self) -> dict:
        """Ferma subito il robot."""
        self.calls.append("stop_robot")
        r = self._send("orchestrator", "start_task", {"task": "stop"})
        return {"status": r.payload.get("status")}

    def look_at_table(self) -> dict:
        """Bicchieri visti dalla camera del tavolo: tipo, confidenza, distanza dalla base del robot."""
        self.calls.append("look_at_table")
        r = self._send("perception", "describe_scene")
        if not r.ok:
            return {"status": "failed", "reason": r.error}
        objs = [{"type": o["label"], "confidence": round(float(o["confidence"]), 2),
                 "distance_cm": round(math.dist([0, 0, 0], o["position_m"]) * 100)}
                for o in r.payload["objects"]]
        return {"status": "ok", "glasses": objs}

    def check_person(self) -> dict:
        """La bocca della persona: vista o no, aperta o chiusa, distanza dalla base del robot."""
        self.calls.append("check_person")
        r = self._send("human_tracking", "find_mouth")
        if not r.ok:
            return {"status": "failed", "reason": r.error}
        p = r.payload
        return {"status": "ok", "mouth_open": p.get("mouth_open"), "reliability": p.get("reliability"),
                "distance_cm": round(math.dist([0, 0, 0], p["position_m"]) * 100),
                "calibrated": p.get("calibrated")}

    def get_robot_state(self) -> dict:
        """Stato del robot (posa, pinza, compiti completati)."""
        self.calls.append("get_robot_state")
        return self._send("digital_twin", "get_state").payload["state"]

    def as_list(self):
        return [self.start_drinking_task, self.stop_robot, self.look_at_table,
                self.check_person, self.get_robot_state]


# Risposte fisse (4 lingue) usate quando l'LLM SCRIVE la chiamata allo strumento invece di farla.
TEMPLATES = {
    "it": {"scene": "Vedo: {items}.", "scene_none": "Non vedo bicchieri sul tavolo.",
           "person": "Ti vedo a {cm} cm, bocca {state}.", "open": "aperta", "closed": "chiusa",
           "state": "Il robot è in {pose}, compiti completati: {n}."},
    "en": {"scene": "I can see: {items}.", "scene_none": "I can't see any glass on the table.",
           "person": "I can see you at {cm} cm, mouth {state}.", "open": "open", "closed": "closed",
           "state": "The robot is in {pose}, tasks completed: {n}."},
    "fr": {"scene": "Je vois : {items}.", "scene_none": "Je ne vois aucun verre sur la table.",
           "person": "Je vous vois à {cm} cm, bouche {state}.", "open": "ouverte", "closed": "fermée",
           "state": "Le robot est en {pose}, tâches terminées : {n}."},
    "ar": {"scene": "أرى: {items}.", "scene_none": "لا أرى أي كأس على الطاولة.",
           "person": "أراك على بعد {cm} سم، الفم {state}.", "open": "مفتوح", "closed": "مغلق",
           "state": "الروبوت في وضع {pose}، المهام المكتملة: {n}."},
}


CONFIRM = {
    "it": "Vuoi che ti porti il bicchiere d'acqua adesso? Dimmi sì.",
    "en": "Do you want me to bring you the glass of water now? Say yes.",
    "fr": "Voulez-vous que je vous apporte le verre d'eau maintenant ? Dites oui.",
    "ar": "هل تريد أن أحضر لك كأس الماء الآن؟ قل نعم.",
}


# risposte che significano "sì" dopo un'offerta d'acqua
YES = {"sì", "si", "certo", "ok", "okay", "va", "bene", "volentieri", "grazie", "yes", "yeah", "sure",
       "please", "oui", "d'accord", "نعم", "ايوه", "أيوه", "اه", "naam"}
NO = {"no", "non", "dopo", "aspetta", "nope", "later", "non", "pas", "لا", "la"}
# frasi in cui l'LLM DICE di agire (portare/preparare l'acqua)
CLAIMS = [r"\bporto\b", r"\bpreparo\b", r"\bsto portando\b", r"\becco l'acqua\b", r"\barrivo\b",
          r"\bbringing\b", r"\bi'll bring\b", r"\bhere is your water\b", r"\bon my way\b",
          r"\bj'apporte\b", r"\bvoici\b", r"أحضر", r"سأحضر"]
OFFER_WORDS = {"acqua", "bere", "water", "drink", "eau", "boire", "ماء", "تشرب"}


def claims_action(reply: str) -> bool:
    low = reply.lower()
    return any(re.search(c, low) for c in CLAIMS)


def offers_water(reply: str) -> bool:
    from agents.conversation_agent import tokenize
    return "?" in reply and bool(tokenize(reply) & OFFER_WORDS)


def text_tool_call(reply: str, names) -> str | None:
    """Se il testo è una chiamata a strumento scritta come JSON (es. {"tool": "look_at_table"}),
    restituisce il nome dello strumento; altrimenti None."""
    m = re.search(r"\{.*\}", reply, flags=re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    name = obj.get("tool") or obj.get("name") or obj.get("function")
    if isinstance(name, dict):
        name = name.get("name")
    return name if name in names else None


class LLMBrain:
    def __init__(self, bus, model, speaker=None, say=None, ollama_url: str = "http://localhost:11434",
                 think: bool = False):
        """model: stringa per LiteLLM (es. "ollama_chat/qwen2.5:7b") oppure un oggetto BaseLlm (test)."""
        for name in ("google_adk", "google.adk", "LiteLLM", "litellm", "httpx"):
            logging.getLogger(name).setLevel(logging.ERROR)
        warnings.filterwarnings("ignore", category=DeprecationWarning)
        warnings.filterwarnings("ignore", category=UserWarning)
        from google.adk.agents import LlmAgent
        from google.adk.runners import InMemoryRunner

        if isinstance(model, str):
            os.environ.setdefault("OLLAMA_API_BASE", ollama_url)
            import litellm
            litellm.suppress_debug_info = True   # niente messaggi "Provider List" nel terminale
            from google.adk.models.lite_llm import LiteLlm
            # think=False -> Ollama "think": false: niente ragionamento lungo, risposte più veloci
            model = LiteLlm(model=model, **({} if think else {"reasoning_effort": "none"}))
        self.tools = CareBotTools(bus)
        self.agent = LlmAgent(name="carebot_brain", model=model, instruction=INSTRUCTION,
                              description="Conversazione e decisioni di CareBot", tools=self.tools.as_list())
        self.runner = InMemoryRunner(agent=self.agent, app_name=APP)
        self.speaker = speaker
        self._say = say or (lambda who, text: print(f"{who}:\n    {text}\n"))
        self.session_id = None
        self.pending_offer = False   # CareBot ha appena offerto l'acqua e aspetta un sì/no

    async def _ask(self, text: str) -> str:
        from google.genai import types
        if self.session_id is None:   # una sessione per tutta la conversazione: l'LLM ricorda
            s = await self.runner.session_service.create_session(app_name=APP, user_id=USER)
            self.session_id = s.id
        msg = types.Content(role="user", parts=[types.Part(text=text)])
        final = ""
        async for ev in self.runner.run_async(user_id=USER, session_id=self.session_id, new_message=msg):
            if ev.is_final_response() and ev.content and ev.content.parts:
                # le parti "thought" sono il ragionamento interno: non si dicono alla persona
                final = "".join(p.text or "" for p in ev.content.parts if not getattr(p, "thought", False)).strip()
        return final

    @staticmethod
    def clean(reply: str) -> str:
        """Qwen3 può scrivere il suo ragionamento tra <think> e </think>: non va detto alla persona."""
        reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.S)
        reply = re.sub(r"^.*?</think>", "", reply, flags=re.S)   # <think> aperto in un pezzo precedente
        return reply.strip()

    def template(self, name: str, result: dict, lang: str) -> str:
        """Risposta senza LLM, costruita SOLO dal risultato vero dello strumento."""
        from agents.conversation_agent import REPLIES
        R = REPLIES.get(lang, REPLIES["en"])
        T = TEMPLATES.get(lang, TEMPLATES["en"])
        if result.get("status") == "failed":
            from agents.conversation_agent import final_text
            return final_text(result, lang)
        if name == "start_drinking_task":
            from agents.conversation_agent import final_text
            return final_text(result, lang)
        if name == "stop_robot":
            return R["stopped"]
        if name == "look_at_table":
            g = result.get("glasses", [])
            if not g:
                return T["scene_none"]
            return T["scene"].format(items=", ".join(f"{x['type']} ({x['distance_cm']} cm)" for x in g))
        if name == "check_person":
            return T["person"].format(cm=result.get("distance_cm"),
                                      state=T["open"] if result.get("mouth_open") else T["closed"])
        if name == "get_robot_state":
            return T["state"].format(pose=result.get("pose"), n=result.get("tasks_done"))
        return R["unknown"]

    def _speak(self, reply: str, lang: str) -> str:
        self._say("CareBot (LLM)", reply)
        if self.speaker:
            self.speaker(reply, lang)
        return reply

    def chat(self, text: str, lang: str = "it") -> str:
        from agents.conversation_agent import match
        self.tools.calls.clear()
        from agents.conversation_agent import final_text
        from safety.safety_controller import is_explicit_request, is_no, is_resume, is_stop, is_yes
        task, _ = match(text)
        if is_stop(text):
            # SICUREZZA: lo stop non dipende MAI dall'LLM (anche parole simili: "pasta" -> "basta")
            self.pending_offer = False
            return self._speak(self.template("stop_robot", self.tools.stop_robot(), lang), lang)
        if is_resume(text):
            # lo sblocco viene SOLO dalla persona: l'LLM non ha nessuno strumento per farlo
            r = self.tools.bus.send(Message("person", "orchestrator", "resume", {}, uuid.uuid4().hex[:8]))
            return self._speak(final_text(r.payload, lang), lang)
        orch = self.tools.bus.agents["orchestrator"]
        if orch.pending is not None and (is_yes(text) or is_no(text)):
            # la CONFERMA (R9) viene SOLO dalla persona, senza passare dall'LLM
            intent = "confirm" if is_yes(text) else "cancel"
            r = self.tools.bus.send(Message("person", "orchestrator", intent, {}, uuid.uuid4().hex[:8]))
            self.pending_offer = False
            return self._speak(final_text(r.payload, lang), lang)
        self.tools.explicit = is_explicit_request(text)
        from agents.conversation_agent import tokenize
        words = tokenize(text)
        if self.pending_offer and words & YES and not words & NO:
            # la persona ha CONFERMATO l'offerta d'acqua: il compito parte sempre (con tutti i controlli),
            # senza dipendere da un LLM piccolo che a volte dice "porto l'acqua" senza farlo
            self.pending_offer = False
            self.tools.explicit = True          # la persona ha confermato un'offerta chiara
            result = self.tools.start_drinking_task()
            return self._speak(self.template("start_drinking_task", result, lang), lang)
        declined = bool(words & NO)
        if declined:
            self.pending_offer = False
        reply = self.clean(asyncio.run(self._ask(f"[lingua: {lang}] {text}")))
        names = {f.__name__ for f in self.tools.as_list()}
        written = text_tool_call(reply, names)
        if written:
            # l'LLM ha SCRITTO la chiamata invece di farla: la eseguiamo noi UNA volta (con le stesse
            # regole di sicurezza) e rispondiamo con un testo fisso basato sul risultato vero.
            # Niente seconda domanda all'LLM: potrebbe far ripartire il compito due volte.
            result = getattr(self.tools, written)()
            reply = self.template(written, result, lang)
        elif reply.lstrip().startswith("{"):
            reply = ""   # JSON non riconosciuto: mai leggerlo alla persona
        if self.tools.bus.agents["orchestrator"].pending is not None:
            # c'è un piano approvato che aspetta il "sì": la frase deve dirlo in modo preciso
            reply = final_text({"status": "awaiting_confirmation"}, lang)
            self.pending_offer = False
        elif self.tools.calls:
            self.pending_offer = False
        elif (task == "drink_water" and not declined) or claims_action(reply):
            # l'LLM NON ha usato lo strumento: non deve dire "porto l'acqua" se non è vero.
            # Risposta onesta: chiede conferma (e al "sì" il compito parte davvero).
            reply = CONFIRM.get(lang, CONFIRM["en"])
            self.pending_offer = True
        elif offers_water(reply) and not declined:
            self.pending_offer = True   # es. "Posso portarti dell'acqua?" (non dopo un "no")
        if not reply:
            reply = {"it": "Scusa, puoi ripetere?", "fr": "Pardon, vous pouvez répéter ?",
                     "ar": "عذراً، هل يمكنك التكرار؟"}.get(lang, "Sorry, can you repeat?")
        return self._speak(reply, lang)


def ollama_alive(base_url: str = "http://localhost:11434", timeout: float = 1.5) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(base_url + "/api/tags", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False
