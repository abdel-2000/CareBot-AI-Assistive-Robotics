"""V11.1: bicchiere dalla camera UGREEN -> ciclo di bevuta (dry-run e MuJoCo)."""
import copy
import os

import pytest

import carebot
from carebot import build, load_config, make_backend
from protocols.messages import Message
from vision.cups_udp import CupsUDPListener
from vision.finto_ugreen import BASE
from vision.table_to_base import TableToBase
from vision.vision_watch import VisionWatch

CAL_OK = {"stato": "ok", "marker_visti": [0, 1, 2, 3], "valida_per_movimento": True,
          "camera_spostata": False, "misure_cm": [38.0, 25.0]}


def pieno(level=85):
    """V11.2: il bicchiere d'acqua della prova reale è al 58%, troppo poco per bere entro 40 gradi (R12):
    per i cicli completi usiamo un bicchiere all'85% (il rifiuto al 58% ha il suo test)."""
    cups = copy.deepcopy(BASE)
    cups[2]["livello"] = level
    return cups


def msg(cups=None, cal=None):
    cups = pieno() if cups is None else cups
    for c in cups:
        c.setdefault("visto_da_s", 5.0)
    return {"tipo_messaggio": "carebot_bicchieri", "versione": 3, "t": 0, "fotogramma": 1,
            "calibrazione": dict(CAL_OK, **(cal or {})), "bicchieri": cups}


class Fresh(CupsUDPListener):
    """Dati sempre 'freschi' (età 0) salvo quando il test sposta l'orologio."""
    def __init__(self):
        self.t = 1000.0
        super().__init__(clock=lambda: self.t)


def make(backend="dry_run", cups=None, cal=None):
    lst = Fresh()
    lst.feed(msg(cups, cal))
    cfg = load_config()
    cfg["safety"]["require_confirmation"] = True     # i vecchi test la spengono (CONFIG_OVERRIDES): qui serve
    be = make_backend(backend, False, cfg)
    kin = None
    if backend == "mujoco":                    # come main.py: con MuJoCo serve la IK vera
        from carebot import make_kinematics
        kin = make_kinematics(cfg)
    bus = build(cfg, log=False, say=lambda *a: None, cups_listener=lst, backend=be, kinematics=kin)
    return bus, lst


def say(bus, text):
    return bus.send(Message("user", "orchestrator", "user_input", {"text": text})).payload


# ---------- trasformazione ----------
def test_trasformazione_simulata():
    t = TableToBase(load_config()["ugreen"]["tavolo_to_base"])
    p = t.to_base(22.8, 9.0)
    assert p == [0.148, -0.31, 0.045]
    assert t.to_table(p) == [22.8, 9.0]
    assert t.meta()["tipo"] == "simulata" and t.meta()["z_misurata"] is False


def test_r17_simulata_vietata_con_robot_fisico():
    from safety.safety_controller import SafetyController
    s = SafetyController(load_config()["safety"])
    meta = {"tipo": "simulata"}
    assert s.check_vision_transform(meta, "mujoco")[0]
    assert s.check_vision_transform(meta, "dry_run")[0]
    assert not s.check_vision_transform(meta, "lerobot")[0]
    assert not s.check_vision_transform({"tipo": "boh"}, "mujoco")[0]


# ---------- dry-run ----------
def test_acqua_dalla_camera_fino_alla_conferma():
    bus, _ = make()
    r = say(bus, "voglio bere acqua")
    assert r["status"] == "awaiting_confirmation" and r["cup"]["id"] == 3
    res = [m for m in bus.history if m.intent == "object_result"][-1].payload
    assert res["position_m"] == [0.175, -0.325, 0.045] and res["source"] == "ugreen_spill_aruco"
    assert res["z_valid"] is False
    assert say(bus, "sì")["status"] == "done"


def test_caffe_rifiutato_per_la_bocca():
    bus, _ = make()
    r = say(bus, "voglio bere caffè")
    assert r["status"] == "failed" and "dark liquid" in r["reason"]


def test_due_acque_chiede_il_numero():
    cups = pieno() + [dict(pieno()[2], id=4, X_cm=18.0, Y_cm=11.0)]
    bus, _ = make(cups=cups)
    r = say(bus, "voglio bere acqua")
    assert r["status"] == "needs_choice" and set(r["candidates"]) == {3, 4}
    r = say(bus, "il numero 4")
    assert r["status"] == "awaiting_confirmation" and r["cup"]["id"] == 4


def test_tolto_prima_del_si():
    bus, lst = make()
    assert say(bus, "voglio bere acqua")["status"] == "awaiting_confirmation"
    lst.t += 2.0
    lst.feed(msg([c for c in pieno() if c["id"] != 3]))
    r = say(bus, "sì")
    assert r["status"] == "failed" and "no longer valid" in r["reason"]
    assert not any(m.intent == "execute" for m in bus.history)


def test_spostato_prima_del_si():
    bus, lst = make()
    assert say(bus, "voglio bere acqua")["status"] == "awaiting_confirmation"
    cups = pieno()
    cups[2].update(X_cm=18.0)
    lst.feed(msg(cups))
    r = say(bus, "sì")
    assert r["status"] == "failed" and "moved by 7.5 cm" in r["reason"]


def test_marker_persi_prima_di_pianificare():
    bus, _ = make(cal={"stato": "vecchia", "valida_per_movimento": False, "marker_visti": [0, 2, 3]})
    r = say(bus, "voglio bere acqua")
    assert r["status"] == "failed" and "calibrazione" in r["reason"]


def test_fuori_portata_rifiutato():
    cups = copy.deepcopy(BASE)
    cups[2].update(X_cm=37.0, Y_cm=1.0)      # angolo del tavolo lontano dalla base: 49 cm > 45 cm
    bus, _ = make(cups=cups)
    r = say(bus, "voglio bere acqua")
    assert r["status"] == "failed" and r["step"] in ("motion", "safety")


# ---------- VisionWatch ----------
def test_vision_watch():
    lst = Fresh()
    lst.feed(msg())
    t2b = TableToBase(load_config()["ugreen"]["tavolo_to_base"])
    cup = {"id": 3, "position_m": t2b.to_base(25.5, 7.5)}

    class B:
        holding = False
    b = B()
    w = VisionWatch(lst, lambda: cup, lambda: b, table_to_base=t2b)
    assert w.check() is None
    cups = copy.deepcopy(BASE)
    cups[2].update(X_cm=21.0)
    lst.feed(msg(cups))
    assert "moved" in w.check()
    b.holding = True                       # dopo la presa il bicchiere vero non conta
    assert w.check() is None
    b.holding = False                      # ...neanche dopo averlo rimesso giù (bug del test "sposta")
    assert w.check() is None
    lst.feed(msg(cal={"valida_per_movimento": False, "stato": "vecchia"}))
    assert "calibration" in w.check()      # la calibrazione conta sempre
    lst.t += 2.0
    assert "stale" in w.check()
    assert VisionWatch(lst, lambda: None, lambda: b).check() is None   # nessun bicchiere scelto


# ---------- MuJoCo (servono mujoco + scena) ----------
def _mujoco_ok():
    try:
        import mujoco  # noqa: F401
    except ImportError:
        return False
    return os.path.exists(os.path.expanduser(load_config()["motion"]["scene_xml"]))


mj = pytest.mark.skipif(not _mujoco_ok(), reason="MuJoCo o scena non disponibili")


@mj
def test_mujoco_sync_mette_il_bicchiere_dove_lo_vede_la_camera():
    import numpy as np
    cfg = load_config()
    be = make_backend("mujoco", False, cfg)
    t2b = TableToBase(cfg["ugreen"]["tavolo_to_base"])
    g = t2b.to_base(22.8, 9.0)
    r = be.place_cups(g, [t2b.to_base(15.9, 12.7)])
    assert r["ok"], r
    m = be.mj
    b = m.mj_name2id(be.m, m.mjtObj.mjOBJ_BODY, "base")
    R, t = be.d.xmat[b].reshape(3, 3), be.d.xpos[b]
    in_base = R.T @ (be.glass_center() - t)
    assert np.linalg.norm(in_base[:2] - np.array(g[:2])) < 0.005
    assert abs(in_base[2] - 0.045) < 0.005


@mj
def test_mujoco_ciclo_completo_con_il_bicchiere_della_camera():
    bus, _ = make("mujoco")
    assert say(bus, "voglio bere acqua")["status"] == "awaiting_confirmation"
    r = say(bus, "sì")
    assert r["status"] == "done", r
    be = bus.agents["execution"].backend
    assert be.at_home()
    off = be.report["glass_back_on_table"]["offset_xy_mm"]
    assert off < 20, off
