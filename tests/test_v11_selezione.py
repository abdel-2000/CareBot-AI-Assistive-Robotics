"""V11: selezione del bicchiere dalla camera UGREEN (senza movimento)."""
import copy

import pytest

from carebot import build, load_config
from protocols.messages import Message
from vision.cup_selector import SCURO, TRASPARENTE, richiesta_bevanda, scegli_id, seleziona
from vision.cups_udp import CupsUDPListener
from vision.finto_ugreen import BASE


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


CAL_OK = {"stato": "ok", "marker_visti": [0, 1, 2, 3], "valida_per_movimento": True,
          "camera_spostata": False, "misure_cm": [38.0, 25.0]}


def msg(cups=None, cal=None):
    cups = copy.deepcopy(BASE) if cups is None else cups
    for c in cups:
        c.setdefault("visto_da_s", 5.0)
        c.setdefault("z_valida", False)
    return {"tipo_messaggio": "carebot_bicchieri", "versione": 3, "t": 0, "fotogramma": 1,
            "calibrazione": dict(CAL_OK, **(cal or {})), "bicchieri": cups}


def listener_with(m, clock=None):
    clock = clock or Clock()
    lst = CupsUDPListener(clock=clock)
    lst.feed(m)
    return lst, clock


# ---------- richiesta ----------
@pytest.mark.parametrize("text,want", [
    ("voglio bere acqua", TRASPARENTE), ("Vorrei un po' d'acqua", TRASPARENTE), ("I want water", TRASPARENTE),
    ("je veux de l'eau", TRASPARENTE), ("أريد ماء", TRASPARENTE),
    ("voglio bere caffè", SCURO), ("voglio un caffe", SCURO), ("coffee please", SCURO), ("أريد قهوة", SCURO),
    ("voglio bere", None), ("acqua o caffè?", None), ("per te", None),
])
def test_richiesta(text, want):
    assert richiesta_bevanda(text) == want


def test_scegli_id():
    assert scegli_id("il numero 3") == 3 and scegli_id("#4") == 4 and scegli_id("il tre") == 3
    assert scegli_id("voglio bere acqua") is None


# ---------- scelta ----------
def test_acqua_sceglie_il_3():
    lst, _ = listener_with(msg())
    s = seleziona(lst.snapshot(), TRASPARENTE)
    assert s["esito"] == "selezionato" and s["bicchiere"]["id"] == 3 and s["movimento_permesso"]
    assert s["z_valida"] is False and "colore non dice" in s["motivo"]


def test_caffe_sceglie_il_1_ma_non_per_la_bocca():
    lst, _ = listener_with(msg())
    s = seleziona(lst.snapshot(), SCURO)
    assert s["esito"] == "selezionato" and s["bicchiere"]["id"] == 1
    assert s["movimento_permesso"] is False


def test_vuoto_mai():
    cups = [c for c in copy.deepcopy(BASE) if c["id"] == 2]
    lst, _ = listener_with(msg(cups))
    for want in (TRASPARENTE, SCURO, None):
        s = seleziona(lst.snapshot(), want)
        assert s["esito"] == "rifiuto" and s["codice"] == "nessun_candidato"
    s = seleziona(lst.snapshot(), TRASPARENTE, scelto_id=2)
    assert s["esito"] == "rifiuto" and s["codice"] == "vuoto"


def test_due_acque_chiede():
    cups = copy.deepcopy(BASE) + [dict(copy.deepcopy(BASE[2]), id=4, X_cm=30.0, Y_cm=18.0)]
    lst, _ = listener_with(msg(cups))
    s = seleziona(lst.snapshot(), TRASPARENTE)
    assert s["esito"] == "chiedi_conferma" and {c["id"] for c in s["candidati"]} == {3, 4}
    s = seleziona(lst.snapshot(), TRASPARENTE, scelto_id=4)
    assert s["esito"] == "selezionato" and s["bicchiere"]["id"] == 4


def test_senza_bevanda_chiede_quale():
    lst, _ = listener_with(msg())
    s = seleziona(lst.snapshot(), None)
    assert s["esito"] == "chiedi_conferma" and {c["id"] for c in s["candidati"]} == {1, 3}


def test_incerto_chiede():
    cups = copy.deepcopy(BASE)
    cups[2].update(stato="pieno", tipo="acqua ?", contenuto="incerto")
    lst, _ = listener_with(msg(cups))
    s = seleziona(lst.snapshot(), TRASPARENTE)
    assert s["esito"] == "chiedi_conferma" and s["codice"] == "incerto"


# ---------- errori ----------
def test_nessun_dato():
    assert seleziona(CupsUDPListener().snapshot(), TRASPARENTE)["codice"] == "nessun_dato"


def test_dati_obsoleti():
    lst, clock = listener_with(msg())
    clock.t += 2.0
    assert seleziona(lst.snapshot(), TRASPARENTE)["codice"] == "dati_obsoleti"


def test_calibrazione_vecchia_rifiutata():
    lst, _ = listener_with(msg(cal={"stato": "vecchia", "marker_visti": [0, 2], "valida_per_movimento": False}))
    s = seleziona(lst.snapshot(), TRASPARENTE)
    assert s["esito"] == "rifiuto" and s["codice"] == "calibrazione_non_valida"


def test_camera_spostata_rifiutata():
    lst, _ = listener_with(msg(cal={"camera_spostata": True, "spostamento_marker_px": 40,
                                    "valida_per_movimento": False}))
    s = seleziona(lst.snapshot(), TRASPARENTE)
    assert s["codice"] == "calibrazione_non_valida" and "spostata" in s["motivo"]


def test_fuori_workspace_escluso():
    cups = copy.deepcopy(BASE)
    cups[2].update(X_cm=80.0)
    lst, _ = listener_with(msg(cups))
    s = seleziona(lst.snapshot(), TRASPARENTE)
    assert s["esito"] == "rifiuto" and {"id": 3, "motivo": "fuori_workspace"} in s["esclusi"]


def test_appena_comparso_e_coordinate_mancanti():
    cups = copy.deepcopy(BASE)
    cups[2]["visto_da_s"] = 0.2
    cups[0].update(X_cm=None, Y_cm=None)
    lst, _ = listener_with(msg(cups))
    s = seleziona(lst.snapshot(), TRASPARENTE)
    motivi = {e["id"]: e["motivo"] for e in s["esclusi"]}
    assert s["esito"] == "rifiuto" and motivi == {1: "coordinate_mancanti", 3: "appena_comparso"}


def test_bicchiere_tolto():
    clock = Clock()
    lst, _ = listener_with(msg(), clock)
    assert seleziona(lst.snapshot(), TRASPARENTE)["bicchiere"]["id"] == 3
    for _ in range(4):                                    # 2 s senza il #3
        clock.t += 0.5
        lst.feed(msg([c for c in copy.deepcopy(BASE) if c["id"] != 3]))
    s = seleziona(lst.snapshot(), TRASPARENTE)
    assert s["esito"] == "rifiuto"
    s = seleziona(lst.snapshot(), TRASPARENTE, scelto_id=3)
    assert s["esito"] == "rifiuto" and s["codice"] == "bicchiere_perso"


def test_bicchiere_spostato_stesso_id():
    clock = Clock()
    lst, _ = listener_with(msg(), clock)
    cups = copy.deepcopy(BASE)
    cups[2].update(X_cm=18.0, Y_cm=10.0)
    clock.t += 0.5
    lst.feed(msg(cups))
    s = seleziona(lst.snapshot(), TRASPARENTE)
    assert s["bicchiere"]["id"] == 3 and s["bicchiere"]["X_cm"] == 18.0


def test_un_fotogramma_mancante_non_perde_il_bicchiere():
    clock = Clock()
    lst, _ = listener_with(msg(), clock)
    clock.t += 0.5
    lst.feed(msg([c for c in copy.deepcopy(BASE) if c["id"] != 3]))
    assert seleziona(lst.snapshot(), TRASPARENTE)["bicchiere"]["id"] == 3


# ---------- attraverso il Perception Agent e lo STOP ----------
def test_agente_e_stop():
    from prova_selezione import ProvaSelezione
    lst, _ = listener_with(msg())
    lst.clock = lambda: lst.latest_rx                    # dati sempre "freschi" nel test
    bus = build(load_config(), log=False, say=lambda *a: None, cups_listener=lst)
    r = bus.send(Message("t", "perception", "select_cup", {"text": "voglio bere acqua"}))
    assert r.ok and r.payload["bicchiere"]["id"] == 3
    p = ProvaSelezione(bus, lst)
    assert p.frase("voglio bere acqua")["esito"] == "selezionato"
    assert p.frase("sì")["esito"] == "confermato"
    assert p.frase("stop")["esito"] == "stop"
    assert bus.agents["orchestrator"].safety.latched
    assert p.frase("voglio bere acqua")["codice"] == "stop_attivo"
    p.frase("riprendi")
    assert p.frase("voglio un caffè")["bicchiere"]["id"] == 1
    # nessun movimento: il backend non ha eseguito niente
    assert not any(m.intent == "execute" for m in bus.history)
