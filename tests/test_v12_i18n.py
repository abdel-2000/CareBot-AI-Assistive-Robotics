"""V12: interfaccia inglese = solo traduzione dei messaggi; italiano invariato."""
import builtins

import i18n
from agents.conversation_agent import REPLIES
from safety.safety_controller import is_recover, is_resume, is_stop, is_yes

RIGHE = [
    "🎙️  Sto ascoltando...",
    "[INVIO = registra] [gemello] aggiornato dalla camera: vuoto (6,10), liquido_scuro (5,18), liquido_trasparente (19,9)",
    "🛑 STOP (vision: ArUco calibration not valid (vecchia, markers [1, 2, 3])) — braccio fermo. Per sbloccare: 'riprendi'.",
    "[cloud] acqua del cloud al 87% (stimato dalla camera), 15 dischi",
    "[cloud] prova di risposta 2/8: 3.5 s  -> NON buona",
    "[cloud] contatto previsto: bordo -1.7 mm avanti, -0.1 mm su, +6.0 mm di lato rispetto al labbro del cloud",
    "[cloud] sip1_hold: bordo-labbro 1.6 mm (avanti -0.5, su -0.3, lato -1.4) | gemello 5.5 mm, labbro spinto 3.2 mm",
    "[cloud] MuJoCo cloud FERMATO",
    "[ugreen] bicchiere #40 liquido_trasparente tavolo X=18.8 Y=8.8 cm -> robot [0.108, -0.312, 0.045] m  (trasformazione SIMULATA, Z non misurata)",
    "[camera durante il movimento] 194 controlli in 19.5 s | età FOTO: media 0.371 s, p95 0.5 s, max 0.58 s (limite 0.8 s) | arrivo messaggi: max 0.31 s | foto oltre 0,5 s: 10",
]
ITALIANO = ("ascoltando", "registra", "gemello", "braccio fermo", "sbloccare", "acqua del", "dischi", "prova di",
            "buona", "previsto", "labbro", "FERMATO", "bicchiere", "tavolo", "misurata", "controlli", "vecchia")


def test_italiano_invariato():
    i18n.set_lang("it")
    try:
        assert builtins.print is i18n._print
        assert all(i18n.tr(r) == r for r in RIGHE)
    finally:
        i18n.set_lang("it")


def test_inglese_senza_parole_italiane():
    i18n.set_lang("en")
    try:
        out = [i18n.tr(r) for r in RIGHE]
        for r in out:
            assert not any(w in r for w in ITALIANO), r
        assert "Listening" in out[0] and "'resume'" in out[2] and "STOPPED" in out[7]
        assert "1.6 mm" in out[6] and "lip pushed 3.2 mm" in out[6]          # i numeri restano identici
    finally:
        i18n.set_lang("it")


def test_parole_vocali_inglesi_gia_nel_safety_controller():
    assert is_stop("Stop!") and is_stop("halt") and is_resume("resume") and is_resume("continue")
    assert is_recover("go home") and is_yes("yes") and not is_recover("stop go home")


def test_risposte_inglesi_complete():
    assert set(REPLIES["en"]) == set(REPLIES["it"])
