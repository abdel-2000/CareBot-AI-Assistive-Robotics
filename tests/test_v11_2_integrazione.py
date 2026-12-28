"""V11.2: livello dell'acqua dalla camera, sorsi dal livello, distanze, Adaptive Speed, marker nel gemello."""
import copy
import os

import pytest

from carebot import build, load_config, make_backend
from motion.adaptive_speed import adapt, ramp
from motion.water import GlassWater
from protocols.messages import Message
from tests.test_v11_1_ciclo_ugreen import Fresh, msg, pieno, say
from vision.finto_ugreen import BASE


def make(backend="dry_run", cups=None, adaptive=True):
    lst = Fresh()
    lst.feed(msg(cups))
    cfg = load_config()
    cfg["safety"]["require_confirmation"] = True
    cfg["adaptive_speed"]["enabled"] = adaptive
    be = make_backend(backend, False, cfg)
    kin = None
    if backend == "mujoco":
        from carebot import make_kinematics
        kin = make_kinematics(cfg)
    return build(cfg, log=False, say=lambda *a: None, cups_listener=lst, backend=be, kinematics=kin), lst


# ---------- livello dell'acqua ----------
def test_set_fraction():
    w = GlassWater(rim_m=0.09, bottom_m=0.0042)
    assert w.set_fraction(0.58) == pytest.approx(0.0522)
    assert w.set_fraction(0.0) == pytest.approx(0.0042)        # mai sotto il fondo
    assert round(w.tilt_needed_deg(0.0522)) == 54


def test_58_per_cento_rifiutato_prima_di_muovere():
    bus, _ = make(cups=pieno(58))
    r = say(bus, "voglio bere acqua")
    assert r["status"] == "failed" and r["step"] == "motion"
    assert "water level too low" in r["reason"] and "safety max is 40" in r["reason"]
    assert not any(m.intent == "execute" for m in bus.history)


def test_85_per_cento_sorsi_calcolati_e_dentro_r12():
    bus, _ = make(cups=pieno(85))
    r = say(bus, "voglio bere acqua")
    assert r["status"] == "awaiting_confirmation"
    plan = [m for m in bus.history if m.intent == "plan_result"][-1].payload
    assert plan["sips_deg"][0] >= 25 and max(plan["sips_deg"]) <= 40
    assert bus.agents["execution"].backend.water.level == pytest.approx(0.0765)
    assert bus.agents["execution"].backend.water.level_source == "stimato_spill"
    assert say(bus, "sì")["sips"] >= 1


def test_senza_camera_sorsi_come_prima():
    from agents.motion_agent import MotionAgent
    cfg = load_config()
    ma = MotionAgent(cfg["robot"], say=lambda *a: None)
    r = ma.on_plan_drink(Message("o", "motion", "plan_drink", {"glass_m": [0, -0.3, 0.045],
                                                              "mouth_m": cfg["scene"]["person"]["mouth_position_m"]}))
    assert "sips_deg" not in r.payload
    assert [w["tilt_deg"] for w in r.payload["waypoints"] if w["name"].endswith("_hold")] == [25.0, 32.0]


# ---------- Adaptive Speed ----------
def test_ramp():
    c = {"far_m": 0.1, "near_m": 0.02, "min_factor": 0.5}
    assert ramp(0.2, c) == 1.0 and ramp(0.01, c) == 0.5 and ramp(0.06, c) == pytest.approx(0.75)
    assert ramp(None, c) == 1.0


def test_adapt_solo_piu_lento_e_stessa_traiettoria():
    wps = [{"name": "approach_glass", "xyz": [0, -0.3, 0.125], "duration_s": 3.0},
           {"name": "descend_glass", "xyz": [0, -0.3, 0.045], "duration_s": 0.8},
           {"name": "touch_lip", "xyz": [0, 0.2, 0.28], "duration_s": 2.0, "contact": True},
           {"name": "home", "xyz": None, "duration_s": 3.0}]
    before = copy.deepcopy(wps)
    out = adapt(wps, [0, -0.3, 0.045], [0, 0.25, 0.28], None)
    for a, b in zip(before, wps):
        assert a["xyz"] == b["xyz"]                          # traiettoria invariata
        assert b["duration_s"] >= a["duration_s"]            # mai più veloce
    assert wps[1]["duration_s"] == 1.6 and wps[1]["speed_reason"] == "glass"
    assert wps[2]["duration_s"] == 2.0                       # contatto: già al minimo, non toccato
    assert out["obstacles"].startswith("non disponibili")


def test_piano_adattato_firmato_dal_safety():
    bus, _ = make(cups=pieno(85), adaptive=True)
    assert say(bus, "voglio bere acqua")["status"] == "awaiting_confirmation"
    orch = bus.agents["orchestrator"]
    assert orch.last_adaptive["changed"]
    assert orch.last_adaptive["total_after_s"] > orch.last_adaptive["total_before_s"]
    assert say(bus, "sì")["status"] == "done"              # il gettone corrisponde al piano adattato


# ---------- MuJoCo ----------
def _mujoco_ok():
    try:
        import mujoco  # noqa: F401
    except ImportError:
        return False
    return os.path.exists(os.path.expanduser(load_config()["motion"]["scene_xml"]))


mj = pytest.mark.skipif(not _mujoco_ok(), reason="MuJoCo o scena non disponibili")


@mj
def test_distanze_e_marker_nel_gemello():
    import mujoco
    cfg = load_config()
    be = make_backend("mujoco", False, cfg)
    d = be.distances()
    assert d["source"] == "simulato" and 0 < d["obstacle_min_m"] <= 0.15
    from vision.table_to_base import TableToBase
    t = TableToBase(cfg["ugreen"]["tavolo_to_base"])
    be.show_table({"markers_m": [t.to_base_plane(X, Y) for X, Y in ((0, 0), (35, 0), (0, 24), (35, 24))],
                   "yaw_rad": 0.0, "marker_cm": 6.0})
    ids = {mujoco.mj_name2id(be.m, mujoco.mjtObj.mjOBJ_BODY, f"cb_marker_{k}") for k in range(4)}
    for g in range(be.m.ngeom):
        if be.m.geom_bodyid[g] in ids:
            assert be.m.geom_contype[g] == 0 and be.m.geom_conaffinity[g] == 0     # solo grafica
    mujoco.mj_step(be.m, be.d)
    assert not any(be.m.geom_bodyid[be.d.contact[i].geom1] in ids or be.m.geom_bodyid[be.d.contact[i].geom2] in ids
                   for i in range(be.d.ncon))


@mj
def test_mujoco_adattivo_stessa_traiettoria_velocita_entro_limiti():
    res = {}
    for adaptive in (False, True):
        bus, _ = make("mujoco", cups=pieno(85), adaptive=adaptive)
        assert say(bus, "voglio bere acqua")["status"] == "awaiting_confirmation"
        r = say(bus, "sì")
        assert r["status"] == "done", r
        res[adaptive] = bus.agents["execution"].backend.report
    safety = load_config()["safety"]["velocity"]
    import numpy as np
    common = [k for k in res[True] if isinstance(res[True][k], dict) and "grasp_point_world" in res[True][k]]
    assert len(common) >= 20
    worst = 0.0
    for k in common:
        a, b = np.array(res[False][k]["grasp_point_world"]), np.array(res[True][k]["grasp_point_world"])
        worst = max(worst, float(np.linalg.norm(a - b)))
        assert res[True][k]["duration_s"] >= res[False][k]["duration_s"]
        assert res[True][k]["v_max_m_s"] <= safety["max_linear_m_s"] + 0.02
    assert worst < 0.005, worst                              # stessa traiettoria (meno di 5 mm)


def test_allontanarsi_non_rallenta():
    """Trovato nei 6 cicli del 25/12: lift_glass rallentato faceva scivolare il bicchiere oltre i 40 mm."""
    wps = [{"name": "grasp_glass", "xyz": [0, -0.3, 0.045], "duration_s": 1.0},
           {"name": "lift_glass", "xyz": [0, -0.3, 0.125], "duration_s": 0.8},
           {"name": "near_mouth", "xyz": [0, 0.15, 0.28], "duration_s": 2.0},
           {"name": "leave_lip", "xyz": [0, 0.10, 0.28], "duration_s": 2.0}]
    adapt(wps, [0, -0.3, 0.045], [0, 0.25, 0.28], None)
    assert wps[1]["duration_s"] == 0.8                      # ci si allontana dal bicchiere
    assert wps[3]["duration_s"] == 2.0                      # ci si allontana dalla bocca
    assert wps[2]["duration_s"] > 2.0                       # ci si avvicina alla bocca


# ---------- V11.3.1: gemello in diretta ----------
@mj
def test_gemello_in_diretta():
    from vision.live_twin import LiveTwin
    from vision.table_to_base import TableToBase
    from tests.test_v11_1_ciclo_ugreen import Fresh, msg, pieno
    cfg = load_config()
    be = make_backend("mujoco", False, cfg)
    lst = Fresh()
    lst.feed(msg(pieno(85)))
    logs = []
    live = LiveTwin(lst, TableToBase(cfg["ugreen"]["tavolo_to_base"]), be, log=logs.append)
    assert live.step() is True                          # prima foto: aggiorna
    assert live.step() is False                         # niente di nuovo: niente
    cups = pieno(85)
    cups[2]["X_cm"] += 0.6                              # tremolio di 6 mm: niente
    lst.feed(msg(cups))
    assert live.step() is False
    cups[2]["X_cm"] += 2.0                              # spostato davvero: aggiorna
    lst.feed(msg(cups))
    assert live.step() is True
    lst.feed(msg(cal={"valida_per_movimento": False, "stato": "vecchia"}))
    assert live.step() is False                         # calibrazione non valida: non tocca niente
    lst.feed(msg([c for c in pieno(85) if c["id"] != 3]))
    be.holding = True
    assert live.step() is False                         # pinza piena: non tocca niente
    be.holding = False
    with live.busy():                                   # durante un comando il thread non entra
        assert not live.lock.acquire(blocking=False)
