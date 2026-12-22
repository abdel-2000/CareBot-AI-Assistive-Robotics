"""Test V7: IK del SO-101 + backend MuJoCo LOCALE + Safety Controller.

Servono MuJoCo e scipy in carebot_venv e la scena ~/so101_bere_v7/scena/scena_so101.xml
(oppure la variabile CAREBOT_SCENE_XML). Se mancano, i test vengono saltati.
Nessun robot, nessun cloud: solo simulazione sul PC.
"""
import copy
import os
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import carebot  # noqa: E402
from carebot import build, load_config, make_backend, make_kinematics, user_says  # noqa: E402

try:
    import mujoco  # noqa: F401
    import scipy  # noqa: F401
    HAVE_MJ = True
    MJ_OK = mujoco.__version__.startswith("3.17")      # con MuJoCo 4.x la presa scivola: fisica testata solo con 3.17
except ImportError:
    HAVE_MJ = MJ_OK = False

SCENE = os.path.expanduser(os.environ.get("CAREBOT_SCENE_XML", load_config()["motion"]["scene_xml"]))
READY = HAVE_MJ and os.path.exists(SCENE)
WHY = "MuJoCo/scipy non installati in questo Python" if not HAVE_MJ else f"scena non trovata: {SCENE}"


def cfg(confirm=False):
    c = copy.deepcopy(load_config())
    c["motion"]["scene_xml"] = SCENE
    c["safety"]["require_confirmation"] = confirm
    return c


_KIN = {}


def kin(c):
    if "k" not in _KIN:
        _KIN["k"] = make_kinematics(c)
    return _KIN["k"]


def plan(c=None):
    c = c or cfg()
    bus = build(c, log=False, kinematics=kin(c), say=lambda w, t: None)
    user_says(bus, "voglio bere")
    return bus, [m for m in bus.history if m.intent == "plan_result"][-1]


@unittest.skipUnless(READY, WHY)
class TestIKPlan(unittest.TestCase):
    def test_every_waypoint_has_joints_and_is_precise(self):
        _, p = plan()
        self.assertTrue(p.ok, p.error)
        self.assertEqual(p.payload["planner"], "so101_ik_v7")
        for w in p.payload["waypoints"]:
            self.assertIn("joints", w, w["name"])
            if w["xyz"] is not None:
                self.assertLess(w["ik_error_mm"], 3.0, w["name"])

    def test_glass_stays_upright_while_held(self):
        """Vertical while carried. V8: tilted ONLY in the drinking steps near the mouth, as planned."""
        c = cfg()
        _, p = plan(c)
        k = kin(c)
        held = False
        for w in p.payload["waypoints"]:
            held = held or w["name"] == "grasp_glass"
            if w["name"] == "release_glass":
                break
            if held:
                q = np.array([w["joints"][j] for j in ["shoulder_pan", "shoulder_lift", "elbow_flex",
                                                       "wrist_flex", "wrist_roll"]])
                axis = k.ik.fk(q)[1] @ k.ik.asse_loc
                tilt = np.degrees(np.arccos(abs(axis[2])))
                self.assertLess(tilt, w.get("tilt_deg", 0.0) + 5.0, w["name"])
                if w.get("tilt_deg", 0.0) > 5.0:
                    self.assertTrue(w["near_person"], w["name"])

    def test_old_home_pose_is_refused_by_safety(self):
        from safety.safety_controller import SafetyController
        s = SafetyController(load_config()["safety"])
        old_home = {"shoulder_pan": 1.0, "shoulder_lift": -1.6, "elbow_flex": 1.55, "wrist_flex": 1.0,
                    "wrist_roll": 0.0, "gripper": 1.0}
        ok, why, _ = s.check_plan([{"name": "home", "xyz": None, "joints": old_home}])
        self.assertFalse(ok)
        self.assertIn("elbow_flex", why)

    def test_ik_plan_runs_in_dry_run(self):
        c = cfg()
        bus = build(c, log=False, kinematics=kin(c), say=lambda w, t: None)
        self.assertEqual(user_says(bus, "voglio bere").payload["status"], "done")


@unittest.skipUnless(READY, WHY)
@unittest.skipUnless(MJ_OK, "fisica testata solo con MuJoCo 3.17.0 (requirements.txt)")
class TestMuJoCoBackend(unittest.TestCase):
    def run_cycle(self, c=None):
        c = c or cfg()
        be = make_backend("mujoco", False, c)
        bus = build(c, log=False, kinematics=kin(c), backend=be, say=lambda w, t: None)
        return bus, be, user_says(bus, "voglio bere")

    def test_full_physical_cycle_without_weld(self):
        bus, be, r = self.run_cycle()
        self.assertEqual(r.payload["status"], "done", r.payload)
        rep = be.report
        self.assertGreater(rep["lift_glass"]["glass_z_m"] - rep["grasp_glass"]["glass_z_m"], 0.05)  # sollevato davvero
        self.assertLess(rep["sip2_hold"]["glass_to_grasp_point_m"], 0.03)                          # V8: tenuto durante il sorso                              # tenuto alla bocca
        self.assertLess(rep["glass_back_on_table"]["offset_xy_mm"], 20.0)                          # rimesso a posto
        self.assertEqual(len(be.executed), 28)   # V8: con la bevuta
        who, moved = be.disturbed()
        self.assertLess(moved, 0.002, who)                    # V7.2: nessun altro oggetto spostato

    def test_v72_sweep_sees_carried_glass_hitting_bottle(self):
        """Il video V7 mostrava la bottiglia caduta: senza trasporto alto il piano deve essere RIFIUTATO."""
        c = cfg()
        c["robot"]["transport_height_m"] = 0.0
        be = make_backend("mujoco", False, c)
        bus = build(c, log=False, kinematics=kin(c), backend=be, say=lambda w, t: None)
        r = user_says(bus, "voglio bere")
        self.assertEqual(r.payload["step"], "safety")
        self.assertIn("carried glass <-> bottiglia", r.payload["reason"])
        self.assertEqual(be.executed, [])

    def test_v72_physics_monitor_stops_unexpected_collision(self):
        """Anche se la previsione non bastasse, la fisica si ferma appena un oggetto si sposta."""
        c = cfg()
        c["robot"]["transport_height_m"] = 0.0
        bus, p = plan(c)
        be = make_backend("mujoco", False, c)
        res = None
        for wp in p.payload["waypoints"]:
            res = be.run_step(wp)
            if not res["ok"]:
                break
        self.assertFalse(res["ok"])
        self.assertIn("unexpected collision", res["error"])
        self.assertIn("bottiglia", res["error"])

    def test_sweep_finds_collision_with_table(self):
        c = cfg()
        be = make_backend("mujoco", False, c)
        k = kin(c)
        q_ok, _, _ = k.solve([0.10, -0.25, 0.10])
        q_bad, _, _ = k.solve([0.10, -0.25, -0.04], q0=q_ok)        # 4 cm dentro il tavolo
        J = lambda q: k.as_dict(q, "open")
        res = be.sweep([{"name": "sopra", "joints": J(q_ok)}, {"name": "dentro", "joints": J(q_bad)}])
        self.assertTrue(any("tavolo" in h for h in res["collisions"]), res)

    def test_safety_refuses_too_fast_real_path(self):
        c = cfg()
        bus, p = plan(c)
        wps = copy.deepcopy(p.payload["waypoints"])
        for w in wps:
            if w["name"] == "pre_mouth":
                w["duration_s"] = 2.0                 # il braccio gira di ~3 rad: percorso lungo, troppo veloce
        be = make_backend("mujoco", False, c)
        ok, why = bus.agents["orchestrator"].safety.check_collisions(be, wps)
        self.assertFalse(ok)
        self.assertIn("speed", why)

    def test_stop_holds_position(self):
        c = cfg()
        be = make_backend("mujoco", False, c)
        be.stop()
        self.assertFalse(be.run_step({"name": "x", "joints": {"shoulder_pan": 0, "shoulder_lift": 0,
                                      "elbow_flex": 0, "wrist_flex": 0, "wrist_roll": 0, "gripper": 1}})["ok"])

    def test_confirmation_still_required_with_mujoco(self):
        c = cfg(confirm=True)
        be = make_backend("mujoco", False, c)
        bus = build(c, log=False, kinematics=kin(c), backend=be, say=lambda w, t: None)
        self.assertEqual(user_says(bus, "voglio bere").payload["status"], "awaiting_confirmation")
        self.assertEqual(be.executed, [])


if __name__ == "__main__":
    unittest.main()
