"""Test V6.1: un gruppo di test per OGNI regola del Safety Controller (R1-R11).
Solo backend dry-run o backend FINTI scritti qui: nessun robot, nessun simulatore, nessun cloud."""
import copy
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import carebot  # noqa: E402
from backends.dry_run_backend import DryRunBackend  # noqa: E402
from carebot import build, load_config, user_says  # noqa: E402
from protocols.messages import Message  # noqa: E402
from safety.safety_controller import SafetyController  # noqa: E402
from vision.mouth_udp import MouthUDPListener  # noqa: E402


def cfg_with(confirm=True, **safety):
    c = copy.deepcopy(load_config())
    c["safety"]["require_confirmation"] = confirm
    c["safety"].update(safety)
    return c


def make(cfg=None, listener=None):
    spoken = []
    bus = build(cfg or cfg_with(), say=lambda w, t: spoken.append((w, t)), log=False, mouth_listener=listener)
    return bus, spoken


def orch(bus):
    return bus.agents["orchestrator"]


def executed(bus):
    return bus.agents["execution"].backend.executed


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeBackend(DryRunBackend):
    """Backend finto: può simulare passi lenti, stop durante il moto, collisioni."""
    name = "fake_robot"

    def __init__(self, on_step=None, collisions=None, supports=False):
        super().__init__()
        self.on_step = on_step
        self.collisions = collisions or []
        self.supports_collision_check = supports

    def run_step(self, wp):
        if self.on_step:
            self.on_step(wp)
        return super().run_step(wp)

    def check_collisions(self, waypoints):
        return list(self.collisions)


def calibrated_listener(clock):
    lis = MouthUDPListener(clock=clock)
    for _ in range(20):
        lis.feed({"valida": True, "stato": "VALIDA", "affidabilita": 0.9, "bocca_camera_m": [0, 0.05, 0.45],
                  "bocca_robot_m": [0.05, 0.25, 0.25], "bocca_aperta": True})
    return lis


# ------------------------------------------------------------------------------------------
class R1EmergencyStop(unittest.TestCase):
    def test_stop_during_motion_halts_remaining_steps(self):
        bus, _ = make(cfg_with(confirm=False))
        s = orch(bus).safety
        be = FakeBackend(on_step=lambda wp: wp["name"] == "lift_glass" and s.estop("person said basta"))
        be.name = "dry_run"
        bus.agents["execution"].backend = be
        r = user_says(bus, "voglio bere")
        self.assertEqual(r.payload["status"], "failed")
        self.assertEqual(be.executed, ["approach_glass", "descend_glass", "grasp_glass", "lift_glass"])   # poi si ferma
        self.assertTrue(be.stopped)

    def test_keyboard_style_stop_and_lock(self):
        bus, _ = make()
        user_says(bus, "STOP!")
        self.assertTrue(orch(bus).safety.latched)
        self.assertEqual(user_says(bus, "voglio bere").payload["step"], "safety")


class R2JointLimits(unittest.TestCase):
    def test_limits_with_margin(self):
        s = SafetyController(load_config()["safety"])
        wp = lambda q: [{"name": "a", "xyz": None, "joints": {"shoulder_pan": q}}]
        self.assertTrue(s.check_plan(wp(1.80))[0])
        self.assertFalse(s.check_plan(wp(1.90))[0])     # 1.91986 - 0.05 = 1.86986


class R3Workspace(unittest.TestCase):
    def test_below_table_and_too_far(self):
        s = SafetyController(load_config()["safety"])
        self.assertIn("height", s.check_plan([{"name": "a", "xyz": [0.2, 0.0, -0.01]}])[1])
        self.assertIn("workspace", s.check_plan([{"name": "a", "xyz": [0.40, 0.25, 0.1]}])[1])


class R4Velocity(unittest.TestCase):
    def setUp(self):
        self.s = SafetyController(load_config()["safety"])

    def test_too_fast_far_from_person(self):
        ok, why, _ = self.s.check_plan([{"name": "a", "xyz": [0.2, 0.0, 0.1]},
                                        {"name": "b", "xyz": [0.2, 0.2, 0.1], "duration_s": 1.0}])  # 0.2 m/s
        self.assertFalse(ok)
        self.assertIn("linear speed", why)

    def test_slower_limit_near_person(self):
        a = {"name": "a", "xyz": [0.2, 0.0, 0.1]}
        b = {"name": "b", "xyz": [0.2, 0.1, 0.1], "duration_s": 1.0}                 # 0.1 m/s
        self.assertTrue(self.s.check_plan([a, b])[0])
        self.assertFalse(self.s.check_plan([a, dict(b, near_person=True)])[0])     # > 0.05 m/s

    def test_joint_speed(self):
        a = {"name": "a", "xyz": None, "joints": {"elbow_flex": 0.0}}
        b = {"name": "b", "xyz": None, "joints": {"elbow_flex": 1.0}, "duration_s": 1.0}   # 1 rad/s
        self.assertIn("joint elbow_flex speed", self.s.check_plan([a, b])[1])

    def test_missing_duration_is_rejected(self):
        ok, why, _ = self.s.check_plan([{"name": "a", "xyz": [0.2, 0, 0.1]}, {"name": "b", "xyz": [0.2, 0.01, 0.1]}])
        self.assertIn("duration_s", why)

    def test_motion_agent_plan_respects_limits(self):
        bus, _ = make(cfg_with(confirm=True))
        user_says(bus, "voglio bere")
        wps = orch(bus).pending["waypoints"]
        for a, b in zip(wps, wps[1:]):
            if a["xyz"] and b["xyz"]:
                v = math.dist(a["xyz"], b["xyz"]) / b["duration_s"]
                lim = 0.05 if (a.get("near_person") or b.get("near_person")) else 0.15
                self.assertLessEqual(v, lim + 1e-9, b["name"])
        self.assertEqual([w["name"] for w in wps if w.get("near_person")], DRINK_NEAR)


class R5WatchdogTimeout(unittest.TestCase):
    def test_slow_step_times_out(self):
        bus, _ = make(cfg_with(confirm=False))
        clock = Clock()
        orch(bus).safety.clock = clock
        def slow(wp):
            clock.t += 100 if wp["name"] == "grasp_glass" else 0.1       # un passo bloccato
        be = FakeBackend(on_step=slow)
        be.name = "dry_run"
        bus.agents["execution"].backend = be
        r = user_says(bus, "voglio bere")
        self.assertIn("timeout", r.payload["reason"])
        self.assertEqual(be.executed, ["approach_glass", "descend_glass", "grasp_glass"])
        self.assertTrue(orch(bus).safety.latched)

    def test_slow_simulator_uses_simulated_time(self):
        """V7.1: una simulazione più lenta del tempo reale NON è un guasto (timeout sul tempo simulato)."""
        bus, _ = make(cfg_with(confirm=False))
        wall = Clock()
        orch(bus).safety.clock = wall
        sim = Clock(0.0)
        def slow_but_correct(wp):
            wall.t += 50.0                      # il PC impiega 50 s veri...
            sim.t += wp["duration_s"]           # ...ma nel simulatore il passo dura quanto previsto
        be = FakeBackend(on_step=slow_but_correct)
        be.name = "dry_run"
        be.clock = sim
        bus.agents["execution"].backend = be
        self.assertEqual(user_says(bus, "voglio bere").payload["status"], "done")

    def test_task_watchdog(self):
        s = SafetyController(load_config()["safety"], clock=Clock())
        wps = [{"name": "a", "xyz": None, "duration_s": 1.0}]
        _, _, tok = s.check_plan(wps)
        s.verify(wps, tok)
        s.clock.t += 1000
        ok, why = s.step_ok(wps[0])
        self.assertFalse(ok)
        self.assertIn("watchdog", why)


class R6Coordinates(unittest.TestCase):
    def test_invalid_glass_coordinates(self):
        for bad in ([float("nan"), 0, 0.05], [0.2, 0.0], [0.2, "x", 0.05], None):
            cfg = cfg_with()
            cfg["scene"]["objects"]["glass"]["position_m"] = bad
            bus, _ = make(cfg)
            r = user_says(bus, "voglio bere")
            self.assertEqual(r.payload["status"], "failed", bad)
            self.assertEqual(executed(bus), [])

    def test_uncalibrated_mouth_never_moves_a_robot(self):
        s = SafetyController(load_config()["safety"])
        ok, why = s.check_mouth({"position_m": [0.2, 0.1, 0.2], "calibrated": False}, "lerobot")
        self.assertFalse(ok)
        self.assertTrue(s.check_mouth({"position_m": [0.2, 0.1, 0.2], "calibrated": False}, "dry_run")[0])


DRINK_NEAR = ["near_mouth", "approach_lip_1", "approach_lip_2", "approach_lip_3", "approach_lip_4",
              "touch_lip_1", "touch_lip", "sip1_tilt", "sip1_hold", "sip1_back", "sip2_tilt", "sip2_hold",
              "sip2_back", "detach_lip", "leave_lip"]   # V8


class R7TrackingLoss(unittest.TestCase):
    def test_tracking_lost_near_person_stops(self):
        clock = Clock()
        lis = calibrated_listener(clock)
        bus, _ = make(cfg_with(confirm=False), listener=lis)
        be = FakeBackend(on_step=lambda wp: setattr(clock, "t", clock.t + 1.5))   # nessuna misura nuova
        be.name = "dry_run"
        bus.agents["execution"].backend = be
        r = user_says(bus, "voglio bere")
        self.assertIn("tracking lost", r.payload["reason"])
        self.assertNotIn("serve", be.executed)                      # non arriva mai alla bocca
        self.assertEqual(be.executed[-1], "pre_mouth")
        self.assertTrue(orch(bus).safety.latched)

    def test_continuous_tracking_completes(self):
        clock = Clock()
        lis = calibrated_listener(clock)
        bus, _ = make(cfg_with(confirm=False), listener=lis)
        def step(wp):
            clock.t += 0.2
            lis.feed({"valida": True, "affidabilita": 0.9, "bocca_robot_m": [0.05, 0.25, 0.25],
                      "bocca_camera_m": [0, 0.05, 0.45], "bocca_aperta": True})   # V8: R13
        be = FakeBackend(on_step=step)
        be.name = "dry_run"
        bus.agents["execution"].backend = be
        self.assertEqual(user_says(bus, "voglio bere").payload["status"], "done")


class R8Collisions(unittest.TestCase):
    def run_with(self, backend):
        bus, _ = make(cfg_with(confirm=False))
        bus.agents["execution"].backend = backend
        return bus, user_says(bus, "voglio bere")

    def test_predicted_collision_is_refused(self):
        be = FakeBackend(collisions=["gripper/table at grasp_glass"], supports=True)
        bus, r = self.run_with(be)
        self.assertIn("collision", r.payload["reason"])
        self.assertEqual(be.executed, [])

    def test_no_collision_runs(self):
        be = FakeBackend(collisions=[], supports=True)
        bus, r = self.run_with(be)
        self.assertEqual(r.payload["status"], "done")

    def test_real_backend_without_collision_check_is_refused(self):
        be = FakeBackend(supports=False)      # name = "fake_robot", non dry-run
        bus, r = self.run_with(be)
        self.assertIn("no collision check", r.payload["reason"])


class R9Confirmation(unittest.TestCase):
    def test_nothing_moves_before_yes(self):
        bus, spoken = make()
        r = user_says(bus, "voglio bere", "it")
        self.assertEqual(r.payload["status"], "awaiting_confirmation")
        self.assertEqual(executed(bus), [])
        self.assertIn("Confermi?", spoken[-1][1])
        self.assertEqual(user_says(bus, "sì", "it").payload["status"], "done")
        self.assertEqual(len(executed(bus)), 28)   # V8: 28 passi con la bevuta

    def test_no_cancels(self):
        bus, _ = make()
        user_says(bus, "voglio bere")
        self.assertEqual(user_says(bus, "no").payload["status"], "cancelled")
        self.assertEqual(executed(bus), [])
        self.assertIsNone(orch(bus).pending)

    def test_confirmation_expires(self):
        bus, _ = make()
        clock = Clock()
        orch(bus).safety.clock = clock
        user_says(bus, "voglio bere")
        clock.t += 60
        r = user_says(bus, "sì")
        self.assertIn("expired", r.payload["reason"])
        self.assertEqual(executed(bus), [])

    def test_stop_clears_pending_plan(self):
        bus, _ = make()
        user_says(bus, "voglio bere")
        user_says(bus, "basta")
        user_says(bus, "riprendi")
        self.assertEqual(user_says(bus, "sì").payload.get("status"), "ignored")    # niente da confermare
        self.assertEqual(executed(bus), [])


class R10Unauthorized(unittest.TestCase):
    def test_only_orchestrator_may_execute(self):
        bus, _ = make()
        for sender in ("brain", "person", "conversation", "perception"):
            r = bus.send(Message(sender, "execution", "execute", {"waypoints": [], "safety_token": "x"}))
            self.assertIn("unauthorized", r.error, sender)

    def test_stop_is_always_allowed(self):
        bus, _ = make()
        r = bus.send(Message("anyone", "execution", "stop", {}))
        self.assertTrue(r.ok)


class R11Logging(unittest.TestCase):
    def test_events_written_to_jsonl(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "safety.jsonl"
            s = SafetyController(load_config()["safety"], log_path=f)
            s.estop("test")
            s.check_plan([{"name": "a", "xyz": [0.1, 0, 0.1]}])      # rifiutato: robot bloccato
            s.reset()
            s.check_plan([{"name": "a", "xyz": [9, 9, 9]}])          # rifiutato: fuori dallo spazio
            rows = [json.loads(x) for x in f.read_text().splitlines()]
            self.assertEqual([r["rule"] for r in rows], ["R1_estop", "R1_latched", "R1_reset", "R3_workspace"])
            self.assertFalse(rows[3]["ok"])


if __name__ == "__main__":
    unittest.main()
