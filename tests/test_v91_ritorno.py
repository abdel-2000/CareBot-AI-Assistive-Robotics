"""Test V9.1: RITORNO SICURO dopo uno stop a metà ("torna a casa").

Esecuzione:  ~/carebot_venv/bin/python -m unittest tests.test_v91_ritorno -v
"""
import copy
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from carebot import build, load_config, make_backend, make_kinematics, user_says  # noqa: E402
from safety.safety_controller import SafetyController, is_recover  # noqa: E402
from safety.stop_monitor import ConditionStop, StopMonitor  # noqa: E402

try:
    import mujoco  # noqa: F401
    import scipy  # noqa: F401
    HAVE_MJ = True
    MJ_OK = mujoco.__version__.startswith("3.17")
except ImportError:
    HAVE_MJ = MJ_OK = False
SCENE = os.path.expanduser(os.environ.get("CAREBOT_SCENE_XML", load_config()["motion"]["scene_xml"]))
READY = HAVE_MJ and os.path.exists(SCENE)


def cfg(confirm=False):
    c = copy.deepcopy(load_config())
    c["motion"]["scene_xml"] = SCENE
    c["safety"]["require_confirmation"] = confirm
    return c


class Words(unittest.TestCase):
    def test_recover_words(self):
        for t in ("torna a casa", "ritorna", "go home", "rentre à la maison", "ارجع"):
            self.assertTrue(is_recover(t), t)
        self.assertFalse(is_recover("voglio bere"))
        self.assertFalse(is_recover("basta, torna"))          # con una parola di stop vince lo STOP

    def test_retreat_allowed_without_tracking(self):
        s = SafetyController({})
        s.tracking_probe = lambda: (False, "face lost")
        self.assertTrue(s.step_ok({"name": "recover_back", "near_person": True, "retreat": True})[0])
        self.assertFalse(s.step_ok({"name": "near_mouth", "near_person": True})[0])   # avvicinarsi: NO


class DryRun(unittest.TestCase):
    def test_dry_run_is_already_home(self):
        bus = build(cfg(), log=False, say=lambda *a: None)
        r = user_says(bus, "torna a casa", "it").payload
        self.assertEqual(r["status"], "already_home")


def stopped_bus(stop_after, confirm=False):
    c = cfg(confirm)
    be = make_backend("mujoco", False, c)
    said = []
    bus = build(c, log=False, kinematics=make_kinematics(c), backend=be,
                say=lambda w, t: said.append(t) if w == "Conversation Agent" else None)
    sf = bus.agents["orchestrator"].safety
    bus.agents["execution"].monitor = StopMonitor(sf, be, [ConditionStop(lambda: stop_after in be.executed)],
                                                  verbose=False, grace_s=0.0)
    r = user_says(bus, "voglio bere", "it")
    if confirm:
        r = user_says(bus, "sì", "it")
    bus.agents["execution"].monitor = None
    return bus, be, sf, said, r.payload


@unittest.skipUnless(READY, "MuJoCo/scipy o scena mancanti")
@unittest.skipUnless(MJ_OK, "fisica testata solo con MuJoCo 3.17.0 (requirements.txt)")
class ReturnWithTiltedGlassAtTheLip(unittest.TestCase):
    """Il caso peggiore: STOP durante il secondo sorso, bicchiere inclinato di 32 gradi sul labbro."""

    @classmethod
    def setUpClass(cls):
        cls.bus, cls.be, cls.sf, cls.said, cls.r0 = stopped_bus("sip2_tilt")
        cls.state = cls.be.state()
        cls.refused_while_latched = user_says(cls.bus, "torna a casa", "it").payload
        user_says(cls.bus, "riprendi", "it")
        cls.r = user_says(cls.bus, "torna a casa", "it").payload
        cls.after = dict(at_home=cls.be.at_home(), disturbed=cls.be.disturbed(), face=cls.be.face_touched(),
                         back=cls.be.report.get("glass_back_on_table"), lip=cls.be.max_lip_seen,
                         said=cls.said[-1], executed=list(cls.be.executed))
        cls.again = user_says(cls.bus, "voglio bere", "it").payload

    def test_was_stopped_tilted_at_the_lip(self):
        self.assertEqual(self.r0["status"], "failed")
        self.assertTrue(self.state["holding"])
        self.assertGreater(self.state["glass_tilt_deg"], 25)

    def test_needs_riprendi_first(self):
        self.assertEqual(self.refused_while_latched["status"], "failed")
        self.assertIn("riprendi", self.refused_while_latched["reason"])

    def test_safe_return_done(self):
        self.assertEqual(self.r["status"], "done", self.r)
        self.assertEqual(self.r["kind"], "recover")
        self.assertTrue(self.after["at_home"])
        self.assertIn("posizione di partenza", self.after["said"])

    def test_upright_first_then_away_then_glass_back(self):
        ex = self.after["executed"]
        i = ex.index("recover_upright")
        self.assertEqual(ex[i:i + 3], ["recover_upright", "recover_back", "recover_up"])
        self.assertLess(self.be.report["recover_upright"]["tilt_deg"], 3.0)
        self.assertLess(self.after["back"]["offset_xy_mm"], 5.0)

    def test_nothing_hit_face_not_touched(self):
        self.assertLess(self.after["disturbed"][1], 0.01, self.after["disturbed"])
        self.assertEqual(self.after["face"], "")
        self.assertLessEqual(self.after["lip"], 0.008)

    def test_new_drink_allowed_and_counted_from_zero(self):
        self.assertEqual(self.again["status"], "done", self.again)
        self.assertEqual(self.again["sips_tried"], 2)


@unittest.skipUnless(READY, "MuJoCo/scipy o scena mancanti")
@unittest.skipUnless(MJ_OK, "fisica testata solo con MuJoCo 3.17.0 (requirements.txt)")
class OtherStops(unittest.TestCase):
    def check(self, stop_after, holding):
        bus, be, sf, said, _ = stopped_bus(stop_after)
        self.assertEqual(be.state()["holding"], holding)
        user_says(bus, "riprendi", "it")
        r = user_says(bus, "torna a casa", "it").payload
        self.assertEqual(r["status"], "done", r)
        self.assertTrue(be.at_home())
        self.assertLess(be.disturbed()[1], 0.01)
        self.assertEqual(user_says(bus, "torna a casa", "it").payload["status"], "already_home")

    def test_stop_while_approaching_the_lip(self):
        self.check("approach_lip_3", True)

    def test_stop_while_carrying_high(self):
        self.check("lift_high", True)

    def test_stop_before_grasp(self):
        self.check("approach_glass", False)


@unittest.skipUnless(READY, "MuJoCo/scipy o scena mancanti")
@unittest.skipUnless(MJ_OK, "fisica testata solo con MuJoCo 3.17.0 (requirements.txt)")
class ReturnNeedsConfirmation(unittest.TestCase):
    def test_confirm_with_yes(self):
        bus, be, sf, said, _ = stopped_bus("lift_high", confirm=True)
        user_says(bus, "riprendi", "it")
        r = user_says(bus, "torna a casa", "it").payload
        self.assertEqual(r["status"], "awaiting_confirmation")
        self.assertIn("ritorno sicuro", said[-1])
        n = len(be.executed)
        self.assertEqual(len(be.executed), n)                       # niente si muove prima del sì
        r = user_says(bus, "sì", "it").payload
        self.assertEqual(r["status"], "done")
        self.assertTrue(be.at_home())


if __name__ == "__main__":
    unittest.main()
