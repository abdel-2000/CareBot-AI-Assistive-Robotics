"""Test V8: la persona BEVE (bordo del bicchiere sul labbro inferiore, sorsi inclinando).

Regole nuove: R12 inclinazione massima / solo vicino alla persona, R13 bocca aperta prima del labbro,
R14 velocità lenta sul labbro + labbro non schiacciato + viso non toccato (MuJoCo).
Esecuzione:  ~/carebot_venv/bin/python -m unittest tests.test_v8_bevuta -v
"""
import copy
import math
import os
import sys
import unittest
from pathlib import Path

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
WHY = "MuJoCo/scipy non installati" if not HAVE_MJ else f"scena non trovata: {SCENE}"


def cfg(confirm=False):
    c = copy.deepcopy(load_config())
    c["motion"]["scene_xml"] = SCENE
    c["safety"]["require_confirmation"] = confirm
    return c


from backends.dry_run_backend import DryRunBackend  # noqa: E402


class FakeBackend(DryRunBackend):
    """Dry run che ricorda i nomi dei passi eseguiti."""
    name = "dry_run"

    # DryRunBackend tiene già la lista self.executed

def plan_and_safety(c=None):
    c = c or cfg()
    bus = build(c, log=False, say=lambda *a: None, kinematics=make_kinematics(c) if READY else None)
    return bus


class DrinkGeometry(unittest.TestCase):
    """Pure geometry (no MuJoCo): same posa(theta, back) as ciclo_bere.py."""

    def setUp(self):
        from agents.motion_agent import MotionAgent
        c = cfg()
        self.m = MotionAgent.__new__(MotionAgent)
        d = c["robot"]["drink"]
        self.m.H, self.m.R, self.m.gap, self.m.lip_dz = d["glass_height_m"], d["glass_radius_m"], d["gap_m"], d["lip_dz_m"]

    def test_rim_on_lower_lip_at_every_tilt(self):
        mouth, AB = [0.05, 0.26, 0.28], [0.0, 1.0, 0.0]
        for theta in (0, 15, 25, 32):
            c, v = self.m._drink_pose(mouth, AB, theta, 0.0)
            t = math.radians(theta)
            n = [AB[0] * math.cos(t), AB[1] * math.cos(t), -math.sin(t)]
            rim = [c[i] + self.m.H / 2 * v[i] + self.m.R * n[i] for i in range(3)]
            want = [mouth[0], mouth[1] - self.m.gap, mouth[2] + self.m.lip_dz]
            self.assertLess(math.dist(rim, want), 0.001, theta)          # il bordo resta sul labbro
            self.assertAlmostEqual(math.degrees(math.acos(v[2])), theta, delta=0.1)

    def test_tilt_towards_the_person(self):
        _, v = self.m._drink_pose([0, 0.3, 0.3], [0.0, 1.0, 0.0], 30, 0.0)
        self.assertGreater(v[1], 0.4)     # la parte alta del bicchiere va verso la bocca


@unittest.skipUnless(READY, WHY)
class DrinkPlan(unittest.TestCase):
    def setUp(self):
        self.bus = plan_and_safety()
        self.bus.agents["execution"].backend = FakeBackend()
        self.r = user_says(self.bus, "voglio bere", "it")

    def test_done_with_two_sips(self):
        self.assertEqual(self.r.payload["status"], "done")
        self.assertEqual(self.r.payload["sips"], 2)
        self.assertEqual(self.r.payload["steps"], 28)

    def test_order_of_drinking(self):
        names = self.bus.agents["execution"].backend.executed
        i = names.index
        self.assertLess(i("grasp_glass"), i("near_mouth"))
        self.assertLess(i("near_mouth"), i("touch_lip"))
        self.assertLess(i("touch_lip"), i("sip1_hold"))
        self.assertLess(i("sip2_back"), i("detach_lip"))
        self.assertLess(i("leave_lip"), i("place_glass"))
        self.assertEqual(names[-1], "home")


@unittest.skipUnless(READY, WHY)
class R12Tilt(unittest.TestCase):
    def _plan(self, sips):
        c = cfg()
        c["robot"]["drink"]["sips_deg"] = sips
        bus = plan_and_safety(c)
        bus.agents["execution"].backend = FakeBackend()
        return bus, user_says(bus, "voglio bere", "it")

    def test_too_much_tilt_refused(self):
        bus, r = self._plan([25.0, 45.0])
        self.assertEqual(r.payload["status"], "failed")
        self.assertEqual(bus.agents["execution"].backend.executed, [])       # niente si muove

    def test_tilt_far_from_person_refused(self):
        s = plan_and_safety().agents["orchestrator"].safety
        wp = {"name": "x", "xyz": [0.1, 0.1, 0.1], "tilt_deg": 20.0, "near_person": False,
              "gripper": "close", "duration_s": 5.0}
        ok, why, _ = s.check_plan([wp])
        self.assertFalse(ok)
        self.assertIn("away from the person", why)

    def test_limit_exactly_ok(self):
        s = plan_and_safety().agents["orchestrator"].safety
        wp = {"name": "x", "xyz": [0.1, 0.1, 0.1], "tilt_deg": 40.0, "near_person": True,
              "gripper": "close", "duration_s": 5.0}
        self.assertTrue(s.check_plan([wp])[0])


@unittest.skipUnless(READY, WHY)
class R13MouthOpen(unittest.TestCase):
    def test_closed_mouth_stops_before_lip(self):
        bus = plan_and_safety()
        be = FakeBackend()
        bus.agents["execution"].backend = be
        bus.agents["orchestrator"].safety.mouth_probe = lambda: (False, "mouth closed")
        r = user_says(bus, "voglio bere", "it")
        self.assertNotEqual(r.payload["status"], "done")
        self.assertIn("near_mouth", be.executed)                  # arriva a 8 cm (non serve la bocca aperta)
        self.assertNotIn("approach_lip_1", be.executed)           # ma NON va verso il labbro
        self.assertTrue(bus.agents["orchestrator"].safety.latched)
        self.assertTrue(any(e["rule"] == "R13_mouth_open" for e in bus.agents["orchestrator"].safety.events))

    def test_mouth_closes_during_sip_stops(self):
        bus = plan_and_safety()
        be = FakeBackend()
        bus.agents["execution"].backend = be
        bus.agents["orchestrator"].safety.mouth_probe = lambda: ("sip1_tilt" not in be.executed, "closed")
        user_says(bus, "voglio bere", "it")
        self.assertEqual(be.executed[-1], "sip1_tilt")             # si ferma al passo dopo


@unittest.skipUnless(READY, WHY)
class R14Contact(unittest.TestCase):
    def test_contact_speed_limit(self):
        s = plan_and_safety().agents["orchestrator"].safety
        a = {"name": "a", "xyz": [0.1, 0.2, 0.3], "gripper": "close", "near_person": True, "duration_s": 1.0}
        b = {"name": "b", "xyz": [0.1, 0.23, 0.3], "gripper": "close", "near_person": True, "contact": True,
             "duration_s": 1.0}                                   # 3 cm in 1 s sul labbro = 0.03 m/s
        ok, why, _ = s.check_plan([a, b])
        self.assertFalse(ok)
        b["duration_s"] = 3.0                                    # 0.01 m/s
        self.assertTrue(s.check_plan([a, b])[0])

    def test_planned_contact_is_slow(self):
        c = cfg()
        bus = plan_and_safety(c)
        bus.agents["execution"].backend = FakeBackend()
        user_says(bus, "voglio bere", "it")
        ev = [e for e in bus.agents["orchestrator"].safety.events if not e["ok"]]
        self.assertEqual(ev, [])


@unittest.skipUnless(READY, WHY)
@unittest.skipUnless(MJ_OK, "fisica testata solo con MuJoCo 3.17.0 (requirements.txt)")
class PhysicsDrink(unittest.TestCase):
    """Ciclo completo in MuJoCo con la scena (sul PC: mesh vere del viso; nel test: quella data)."""

    @classmethod
    def setUpClass(cls):
        c = cfg()
        cls.be = make_backend("mujoco", False, c)
        bus = build(c, log=False, say=lambda *a: None, kinematics=make_kinematics(c), backend=cls.be)
        cls.r = user_says(bus, "voglio bere", "it")
        cls.rep = cls.be.report

    def test_done(self):
        self.assertEqual(self.r.payload["status"], "done", self.r.payload)

    def test_real_tilt_and_rim_on_lip(self):
        for k, deg in (("touch_lip", 15), ("sip1_hold", 25), ("sip2_hold", 32)):
            self.assertAlmostEqual(self.rep[k]["tilt_deg"], deg, delta=2.0, msg=k)
            self.assertLess(self.rep[k]["rim_to_lip_mm"], 10.0, k)
            self.assertLess(self.rep[k]["glass_to_grasp_point_m"], 0.01, k)   # tenuto, non scivola

    def test_lip_not_crushed_and_faces(self):
        self.assertLessEqual(self.be.max_lip_seen, 0.008)
        self.assertEqual(self.rep["touch_lip"]["face"], "mezza")
        self.assertEqual(self.rep["near_mouth"]["face"], "aperta")
        self.assertEqual(self.rep["leave_lip"]["face"], "chiusa")

    def test_upright_when_carried_and_back_on_table(self):
        self.assertLess(self.rep["lift_high"]["tilt_deg"], 3.0)
        self.assertLess(self.rep["return_high"]["tilt_deg"], 3.0)
        self.assertLess(self.rep["glass_back_on_table"]["offset_xy_mm"], 20.0)
        who, dd = self.be.disturbed()
        self.assertLess(dd, 0.01, who)


if __name__ == "__main__":
    unittest.main()
