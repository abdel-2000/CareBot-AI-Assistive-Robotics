"""Test V10: backend LeRobot (SO-101 vero) provato con il SO-101 FINTO, senza hardware.

Esecuzione:  ~/carebot_venv/bin/python -m unittest tests.test_v10_lerobot -v
"""
import copy
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backends.joint_map import JointMap  # noqa: E402
from backends.so101_driver import FakeSO101, SO101Driver  # noqa: E402
from carebot import ROOT, build, load_config, make_backend, make_kinematics, user_says  # noqa: E402
from motion.kinematics import HOME  # noqa: E402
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
WARP = 20.0


def cfg(calibrated=True, move=None, confirm=False):
    c = copy.deepcopy(load_config())
    c["motion"]["scene_xml"] = SCENE
    c["safety"]["require_confirmation"] = confirm
    c["lerobot"]["fake_time_warp"] = WARP
    c["lerobot"]["calibrated"] = calibrated
    if move is not None:
        c["_move_real_robot"] = move
    return c


def fake_bus(c, real=False, driver=None):
    """real=True: backend che si comporta come il robot VERO (fake=False) ma con il driver finto."""
    be = make_backend("fake_robot", False, c, driver=driver)
    if real:
        be.fake = False
        be.warp = 1.0
    said = []
    bus = build(c, log=False, kinematics=make_kinematics(c), backend=be,
                say=lambda w, t: said.append(t) if w == "Conversation Agent" else None)
    return bus, be, said


class Map(unittest.TestCase):
    def test_round_trip_with_signs_and_offsets(self):
        jm = JointMap({"joint_map": {"shoulder_pan": {"sign": -1, "offset_deg": 12.5},
                                     "elbow_flex": {"sign": 1, "offset_deg": -90}},
                       "gripper_map": {"closed_rad": 0.0, "open_rad": 1.0, "closed_pct": 2, "open_pct": 60}})
        q = [0.3, -1.2, 1.5, 0.9, -0.4, 0.7]
        pos = jm.to_robot(q)
        self.assertAlmostEqual(pos["shoulder_pan"], -math.degrees(0.3) + 12.5)
        self.assertAlmostEqual(pos["gripper"], 2 + 0.7 * 58)
        for a, b in zip(jm.to_model(pos), q):
            self.assertAlmostEqual(a, b, places=9)

    def test_not_calibrated_by_default(self):
        self.assertFalse(JointMap(load_config()["lerobot"]).calibrated)


class Driver(unittest.TestCase):
    def test_without_lerobot_clear_message(self):
        try:
            import lerobot  # noqa: F401
            self.skipTest("LeRobot installato qui")
        except ImportError:
            pass
        with self.assertRaises(RuntimeError) as cm:
            SO101Driver("/dev/null").connect()
        self.assertIn("lerobot_venv", str(cm.exception))

    def test_fake_clips_like_lerobot(self):
        f = FakeSO101(max_relative_target_deg=5.0)
        f.connect()
        sent = f.write({"shoulder_pan": 40.0})
        self.assertAlmostEqual(sent["shoulder_pan"], 5.0)            # come max_relative_target

    def test_read_tool_fake(self):
        out = subprocess.run([sys.executable, "-m", "backends.leggi_so101", "--fake", "--volte", "2"],
                             cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("SOLA LETTURA", out.stdout)
        self.assertIn("offset_deg", out.stdout)


@unittest.skipUnless(READY and MJ_OK, "MuJoCo 3.17 / scena mancanti (serve il gemello MuJoCo)")
class ReadOnlyAndCalibration(unittest.TestCase):
    def test_read_only_never_writes(self):
        bus, be, said = fake_bus(cfg(move=False))
        r = user_says(bus, "voglio bere", "it").payload
        self.assertEqual(r["status"], "failed")
        self.assertIn("READ-ONLY", r["reason"])
        user_says(bus, "basta", "it")
        self.assertEqual(be.driver.writes, 0)                         # NESSUN comando ai motori

    def test_not_calibrated_does_not_move(self):
        bus, be, said = fake_bus(cfg(calibrated=False), real=True)     # come il robot VERO
        before = be.driver.read()
        r = user_says(bus, "voglio bere", "it").payload
        self.assertIn("not calibrated", r["reason"])
        after = be.driver.read()
        self.assertLess(max(abs(before[m] - after[m]) for m in before), 0.5)


@unittest.skipUnless(READY and MJ_OK, "MuJoCo 3.17 / scena mancanti (serve il gemello MuJoCo)")
class FullCycleOnFakeRobot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bus, cls.be, cls.said = fake_bus(cfg(calibrated=False))   # V10.0.1: come dal config di default
        cls.r = user_says(cls.bus, "voglio bere", "it").payload

    def test_done_28_steps_back_home(self):
        self.assertEqual(self.r["status"], "done", self.r)
        self.assertEqual(len(self.be.executed), 28)
        self.assertTrue(self.be.at_home())

    def test_motors_followed_the_commands(self):
        worst = max(v["worst_lag"][1] for v in self.be.report.values())
        self.assertLess(worst, 0.15)

    def test_plan_is_slower_on_the_real_robot(self):
        self.assertEqual(self.bus.agents["motion"].time_scale, 2.0)


@unittest.skipUnless(READY and MJ_OK, "MuJoCo 3.17 / scena mancanti (serve il gemello MuJoCo)")
class Faults(unittest.TestCase):
    def test_stuck_motor_stops_the_arm(self):
        bus, be, said = fake_bus(cfg())
        be.driver.stuck.add("elbow_flex")                             # urto / cavo / mano
        r = user_says(bus, "voglio bere", "it").payload
        self.assertEqual(r["status"], "failed")
        self.assertIn("elbow_flex does not follow", r["reason"])
        self.assertTrue(be.stopped)

    def test_read_error_stops_the_arm(self):
        bus, be, said = fake_bus(cfg())
        user_says(bus, "voglio bere", "it")                            # un ciclo buono
        be.driver.fail_reads = 1
        bus.agents["orchestrator"].safety.last_done = None
        r = user_says(bus, "voglio bere", "it").payload
        self.assertEqual(r["status"], "failed")
        self.assertIn("not readable", r["reason"])                     # rifiutato PRIMA di muovere

    def test_read_error_during_motion_stops_the_arm(self):
        bus, be, said = fake_bus(cfg())
        orig = be.driver.read
        n = {"k": 0}

        def flaky():
            n["k"] += 1
            if 200 < n["k"] < 205:
                raise IOError("bus")
            return orig()
        be.driver.read = flaky
        r = user_says(bus, "voglio bere", "it").payload
        self.assertEqual(r["status"], "failed")
        self.assertIn("read failed during", r["reason"])
        self.assertTrue(be.stopped)

    def test_keyboard_stop_then_safe_return(self):
        bus, be, said = fake_bus(cfg())
        sf = bus.agents["orchestrator"].safety
        bus.agents["execution"].monitor = StopMonitor(sf, be, [ConditionStop(lambda: "near_mouth" in be.executed)],
                                                      verbose=False, grace_s=0.0)
        r = user_says(bus, "voglio bere", "it").payload
        self.assertIn("stopped during motion", r["reason"])
        p0 = be.driver.read()
        time.sleep(0.3)
        p1 = be.driver.read()
        self.assertLess(max(abs(p0[m] - p1[m]) for m in p0), 1.0)    # il braccio TIENE la posizione
        self.assertTrue(be.holding)
        bus.agents["execution"].monitor = None
        user_says(bus, "riprendi", "it")
        r = user_says(bus, "torna a casa", "it").payload
        self.assertEqual(r["status"], "done", r)
        self.assertTrue(be.at_home())

    def test_close_away_from_home_keeps_torque(self):
        bus, be, said = fake_bus(cfg())
        be.driver.write({"shoulder_pan": be.driver.read()["shoulder_pan"] + 30})
        time.sleep(0.1)
        msg = be.close()
        self.assertIn("NON è a casa", msg)
        self.assertTrue(be.driver.torque)                              # il braccio non cade


@unittest.skipUnless(READY and MJ_OK, "MuJoCo 3.17 / scena mancanti (serve il gemello MuJoCo)")
class Twin(unittest.TestCase):
    def test_twin_follows_real_joints_and_holds_glass(self):
        bus, be, said = fake_bus(cfg())
        be.holding = True
        be._sync_twin()
        t = be.twin
        self.assertLess(float(abs(t.q6()[:5] - be.q6()[:5]).max()), 1e-6)
        self.assertLess(t.glass_in_gripper(), 0.002)                  # bicchiere del gemello nella pinza


@unittest.skipUnless(READY and MJ_OK, "MuJoCo 3.17 / scena mancanti (serve il gemello MuJoCo)")
class R16Stages(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()) / "cicli.jsonl"

    def run_stage(self, stage, mouth_source="simulated"):
        c = cfg()
        c["lerobot"]["stage"] = stage
        bus, be, said = fake_bus(c, real=True)
        bus.agents["orchestrator"].cycles_log = str(self.tmp)
        if mouth_source != "simulated":
            ht = bus.agents["human_tracking"]
            old = ht._from_config

            def fake_webcam(msg):
                r = old(msg)
                r.payload["source"] = mouth_source
                return r
            ht._from_config = fake_webcam
        return user_says(bus, "voglio bere", "it").payload, be

    def test_senza_persona_refuses_webcam_mouth(self):
        r, be = self.run_stage("senza_persona", "webcam_mediapipe")
        self.assertIn("senza_persona", r["reason"])
        self.assertEqual(be.driver.writes, 0)

    def test_persona_needs_mannequin_cycles(self):
        r, be = self.run_stage("persona")
        self.assertIn("mannequin cycles", r["reason"])
        self.assertEqual(be.driver.writes, 0)

    def test_persona_allowed_after_5_mannequin_cycles(self):
        self.tmp.parent.mkdir(parents=True, exist_ok=True)
        self.tmp.write_text("".join(json.dumps({"stage": "manichino", "ok": True}) + "\n" for _ in range(5)))
        from safety.safety_controller import SafetyController
        s = SafetyController({})

        class B:
            name, move, fake = "lerobot", True, False
        self.assertTrue(s.check_stage(B(), {"source": "webcam_mediapipe"}, "persona", self.tmp)[0])
        self.assertFalse(s.check_stage(B(), {"source": "webcam_mediapipe"}, "persona", self.tmp, 6)[0])

    def test_fake_robot_cycles_are_not_counted(self):
        c = cfg()
        c["lerobot"]["stage"] = "manichino"
        bus, be, said = fake_bus(c)
        bus.agents["orchestrator"].cycles_log = str(self.tmp)
        self.assertEqual(user_says(bus, "voglio bere", "it").payload["status"], "done")
        self.assertFalse(self.tmp.exists())                            # il robot finto non conta per R16


if __name__ == "__main__":
    unittest.main()
