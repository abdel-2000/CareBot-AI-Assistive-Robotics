"""Conversation Agent (V2: regole fisse + voce, 4 lingue).

- Capisce la richiesta con parole chiave (inglese, italiano, francese, arabo).
- Risponde nella lingua dell'utente: quella rilevata da Whisper, oppure
  indovinata dalle parole chiave (modalità testo).
- Se c'è uno "speaker" (Piper), la risposta viene anche detta a voce.
"""
from __future__ import annotations

import re
from typing import Callable

from agents.base import BaseAgent
from protocols.messages import Message

# compito -> lingua -> parole chiave
# NB: niente "ma" (acqua in arabo): in italiano "ma" vuol dire "però" e
# farebbe partire il robot per sbaglio.
KEYWORDS = {
    "drink_water": {
        "en": ["water", "drink", "thirsty"],
        "it": ["acqua", "bere", "bevo", "sete", "bevuta", "portami", "bicchiere"],
        "fr": ["eau", "boire", "soif"],
        "ar": ["ماء", "الماء", "مويه", "اشرب", "أشرب", "عطشان", "عطشانة", "atshan"],
    },
    "stop": {
        "en": ["stop"],
        "it": ["basta", "ferma", "fermati", "fermo"],
        "fr": ["arrête", "arrete", "arrêtez"],
        "ar": ["قف", "توقف", "وقف"],
    },
}

# parole frequenti, solo per indovinare la lingua quando non c'è Whisper
LANG_HINTS = {
    "en": ["i", "would", "like", "some", "please", "the", "want"],
    "it": ["vorrei", "un", "po", "per", "favore", "voglio", "ho", "mi", "non", "adesso", "grazie", "ciao",
           "hai", "il", "la", "che", "sei", "come", "trovato", "dove", "puoi", "sono", "pronto", "aspetta"],
    "fr": ["je", "voudrais", "veux", "de", "du", "s'il", "vous", "plait", "plaît", "j'ai"],
    "ar": ["أريد", "اريد", "من", "فضلك", "انا", "أنا", "ana"],
}

REPLIES = {
    "en": {
        "choose": "I see more than one possible glass: {ids}. Tell me the number.",
        "recover_confirm": "I prepared the safe return: I straighten the glass, move away slowly and put it back. Do you confirm? Say yes.",
        "recovered": "Done: I am back in the start position.",
        "already_home": "I am already in the start position.",
        "stopped_motion": "I stopped immediately: the arm is holding still where it is. Move away calmly. Say 'resume' to unlock.",
        "not_home": "The arm is not in its start position after the stop: for safety I will not start again. Say 'go home' for the safe return.",
        "not_reached": "The water did not reach your mouth: there is too little in the glass. I put the glass back.",
        "drank": "You had {n} sips. I put the glass back.",
        "confirm": "I found the glass and prepared a safe movement. Do you confirm? Say yes.",
        "confirm_one": "I found the glass, but the arm can do only ONE sip here (the second is not reachable). Do you confirm one sip? Say yes.",
        "cancelled": "Ok, I will not move.",
        "expired": "Too much time has passed. Ask me again if you want water.",
        "resumed": "Ok, I can move again.",
        "locked": "I am stopped for safety. Say resume when you want to continue.",
        "cooldown": "You just had a drink. If you want more water, say: I want to drink again.",
        "understood": "Request understood.",
        "ready": "Done: I brought you the glass and put it back.",
        "stopped": "Task stopped. The robot is safe.",
        "failed": "Sorry, I could not complete the task: {reason}",
        "unknown": "Sorry, I did not understand. You can ask me for some water.",
    },
    "it": {
        "choose": "Vedo più bicchieri possibili: {ids}. Dimmi il numero.",
        "recover_confirm": "Ho preparato il ritorno sicuro: raddrizzo il bicchiere, mi allontano piano e lo rimetto al suo posto. Confermi? Di' sì.",
        "recovered": "Fatto: sono tornato alla posizione di partenza.",
        "already_home": "Sono già nella posizione di partenza.",
        "stopped_motion": "Mi sono fermato subito: il braccio è fermo dov'è. Allontanati con calma. Poi di' 'riprendi' e 'torna a casa'.",
        "not_home": "Il braccio non è nella posizione di partenza dopo lo stop: per sicurezza non riparto. Di' 'torna a casa' per il ritorno sicuro.",
        "not_reached": "L'acqua non è arrivata alla bocca: nel bicchiere ce n'è troppo poca. Ho rimesso il bicchiere al suo posto.",
        "drank": "Hai bevuto {n} sorsi. Ho rimesso il bicchiere al suo posto.",
        "confirm": "Ho trovato il bicchiere e preparato un movimento sicuro. Confermi? Di' sì.",
        "confirm_one": "Ho trovato il bicchiere, ma qui il braccio può fare un solo sorso (il secondo non è raggiungibile). Confermi un sorso? Di' sì.",
        "cancelled": "Va bene, non mi muovo.",
        "expired": "È passato troppo tempo. Chiedimi di nuovo se vuoi l'acqua.",
        "resumed": "Va bene, posso muovermi di nuovo.",
        "locked": "Sono fermo per sicurezza. Dimmi riprendi quando vuoi continuare.",
        "cooldown": "Hai appena bevuto. Se vuoi ancora acqua, dimmi: voglio bere ancora.",
        "understood": "Ho capito, arrivo.",
        "ready": "Fatto: ti ho portato il bicchiere e l'ho rimesso al suo posto.",
        "stopped": "Mi sono fermato. Il robot è al sicuro.",
        "failed": "Mi dispiace, non sono riuscito a completare il compito: {reason}",
        "unknown": "Scusa, non ho capito. Puoi chiedermi dell'acqua.",
    },
    "fr": {
        "choose": "Je vois plusieurs verres possibles : {ids}. Dites-moi le numéro.",
        "recover_confirm": "J'ai préparé le retour sûr : je redresse le verre, je m'éloigne doucement et je le remets à sa place. Vous confirmez ? Dites oui.",
        "recovered": "C'est fait : je suis revenu en position de départ.",
        "already_home": "Je suis déjà en position de départ.",
        "stopped_motion": "Je me suis arrêté tout de suite : le bras reste immobile là où il est. Éloignez-vous calmement. Dites 'reprends' pour débloquer.",
        "not_home": "Le bras n'est pas en position de départ après l'arrêt : par sécurité je ne repars pas. Dites « rentre à la maison » pour le retour sûr.",
        "not_reached": "L'eau n'est pas arrivée à la bouche : il y en a trop peu dans le verre. J'ai remis le verre à sa place.",
        "drank": "Vous avez bu {n} gorgées. J'ai remis le verre à sa place.",
        "confirm": "J'ai trouvé le verre et préparé un mouvement sûr. Vous confirmez ? Dites oui.",
        "confirm_one": "J'ai trouvé le verre, mais ici le bras ne peut faire qu'UNE gorgée (la deuxième n'est pas atteignable). Vous confirmez une gorgée ? Dites oui.",
        "cancelled": "D'accord, je ne bouge pas.",
        "expired": "Trop de temps est passé. Redemandez-moi si vous voulez de l'eau.",
        "resumed": "D'accord, je peux bouger à nouveau.",
        "locked": "Je suis arrêté par sécurité. Dites reprends pour continuer.",
        "cooldown": "Vous venez de boire. Si vous voulez encore de l'eau, dites : je veux boire encore.",
        "understood": "J'ai compris, j'arrive.",
        "ready": "C'est fait : je vous ai apporté le verre et je l'ai remis à sa place.",
        "stopped": "Je me suis arrêté. Le robot est en sécurité.",
        "failed": "Désolé, je n'ai pas pu terminer la tâche : {reason}",
        "unknown": "Désolé, je n'ai pas compris. Vous pouvez me demander de l'eau.",
    },
    "ar": {
        "choose": "أرى أكثر من كأس ممكن: {ids}. قل لي الرقم.",
        "recover_confirm": "جهزت الرجوع الآمن: أعدل الكأس، أبتعد ببطء وأعيده إلى مكانه. هل تؤكد؟ قل نعم.",
        "recovered": "تم: عدت إلى وضع البداية.",
        "already_home": "أنا بالفعل في وضع البداية.",
        "stopped_motion": "توقفت فورًا: الذراع ثابتة في مكانها. ابتعد بهدوء. قل 'استمر' لإلغاء القفل.",
        "not_home": "الذراع ليست في وضع البداية بعد التوقف: للسلامة لن أبدأ من جديد. قل 'ارجع' للرجوع الآمن.",
        "not_reached": "لم يصل الماء إلى فمك: الماء في الكأس قليل جدًا. أعدت الكأس إلى مكانه.",
        "drank": "شربت {n} رشفات. أعدت الكأس إلى مكانه.",
        "confirm": "وجدت الكأس وجهزت حركة آمنة. هل تؤكد؟ قل نعم.",
        "confirm_one": "وجدت الكأس، لكن الذراع يستطيع هنا رشفة واحدة فقط (الثانية غير ممكنة). هل تؤكد رشفة واحدة؟ قل نعم.",
        "cancelled": "حسناً، لن أتحرك.",
        "expired": "مر وقت طويل. اطلب مني مرة أخرى إذا أردت الماء.",
        "resumed": "حسناً، يمكنني التحرك مرة أخرى.",
        "locked": "أنا متوقف من أجل السلامة. قل استمر عندما تريد المتابعة.",
        "cooldown": "لقد شربت للتو. إذا أردت المزيد من الماء، قل: أريد أن أشرب مرة أخرى.",
        "understood": "فهمت طلبك.",
        "ready": "تم: أحضرت لك الكأس وأعدته إلى مكانه.",
        "stopped": "توقفت. الروبوت في أمان.",
        "failed": "عذراً، لم أستطع إكمال المهمة: {reason}",
        "unknown": "عذراً، لم أفهم. يمكنك أن تطلب مني الماء.",
    },
}


def tokenize(text: str) -> set[str]:
    """Parole minuscole; l'apostrofo separa ("d'acqua" -> "d", "acqua")."""
    return set(re.findall(r"\w+", text.lower()))


def match(text: str) -> tuple[str, str | None]:
    """Restituisce (compito, lingua della parola chiave trovata)."""
    words = tokenize(text)
    for task, by_lang in KEYWORDS.items():
        for lang, keys in by_lang.items():
            if words & {k.lower() for k in keys}:
                return task, lang
    return "unknown", None


def guess_lang(text: str, keyword_lang: str | None, default: str = "en") -> str:
    words = tokenize(text)
    scores = {lang: len(words & set(h)) for lang, h in LANG_HINTS.items()}
    if keyword_lang:
        scores[keyword_lang] += 2
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else default


class ConversationAgent(BaseAgent):
    name = "conversation"
    title = "Conversation Agent"

    def __init__(self, speaker: Callable[[str, str], None] | None = None, **kw):
        super().__init__(**kw)
        self.speaker = speaker
        self.lang_by_task: dict[str, str] = {}

    def reply_text(self, key: str, lang: str, **fmt) -> str:
        return REPLIES.get(lang, REPLIES["en"])[key].format(**fmt)

    def talk(self, text: str, lang: str) -> None:
        self.say(text)
        if self.speaker:
            self.speaker(text, lang)

    def on_user_text(self, msg: Message) -> Message:
        text = msg.payload.get("text", "")
        task, kw_lang = match(text)
        lang = msg.payload.get("lang") or guess_lang(text, kw_lang)
        if lang not in REPLIES:
            lang = "en"
        self.lang_by_task[msg.task_id] = lang
        self.talk(self.reply_text("unknown" if task == "unknown" else "understood", lang), lang)
        return msg.reply("task_request", {"task": task, "text": text, "lang": lang})

    def on_final_report(self, msg: Message) -> Message:
        lang = msg.payload.get("lang") or self.lang_by_task.pop(msg.task_id, None) or "en"
        self.lang_by_task.pop(msg.task_id, None)
        if lang not in REPLIES:
            lang = "en"
        text = final_text(msg.payload, lang)
        self.talk(text, lang)
        return msg.reply("spoken", {"text": text, "lang": lang})


def final_text(report: dict, lang: str) -> str:
    """Frase per la persona a partire dal risultato VERO del compito (usata anche dal cervello LLM)."""
    R = REPLIES.get(lang, REPLIES["en"])
    status = report.get("status")
    if status == "already_home":
        return R["already_home"]
    if status == "done" and report.get("kind") == "recover":
        return R["recovered"]
    if status == "awaiting_confirmation" and report.get("kind") == "recover":
        return R["recover_confirm"]
    if status == "done":
        if report.get("sips"):
            return R["drank"].format(n=report["sips"])
        if report.get("sips_tried"):
            return R["not_reached"]               # gesto fatto, ma l'acqua non è arrivata: lo diciamo
        return R["ready"]
    if status == "stopped":
        return R["stopped"]
    if status == "resumed":
        return R["resumed"]
    if status == "awaiting_confirmation":
        if report.get("sips_reduced") and report.get("sips_planned") == 1:      # V11.4.2
            return R["confirm_one"]
        return R["confirm"]
    if status == "cancelled":
        return R["cancelled"]
    if status == "needs_choice":                          # V11.1: più bicchieri possibili
        return R["choose"].format(ids=", ".join(f"#{i}" for i in report.get("candidates", [])))
    reason = report.get("reason") or report.get("failed_step") or "unknown error"
    if reason.startswith("stopped during motion"):
        return R["stopped_motion"]
    if reason.startswith("robot not at home"):
        return R["not_home"]
    if reason.startswith("emergency stop"):
        return R["locked"]
    if reason.startswith("task just completed"):
        return R["cooldown"]
    if reason.startswith("confirmation expired"):
        return R["expired"]
    if lang == "en":                              # V12: il motivo detto in inglese (solo traduzione del testo)
        from i18n import tr
        reason = tr(reason, force_en=True)
    return R["failed"].format(reason=reason)
