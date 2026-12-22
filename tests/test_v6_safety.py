"""Test V6: Safety Controller indipendente (solo libreria standard)."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from carebot import build, load_config, user_says  # noqa: E402
import carebot  # noqa: E402
# i test delle versioni precedenti non usano la conferma dell'utente (R9): la provano i test V6.1
carebot.CONFIG_OVERRIDES["safety"] = {"require_confirmation": False}
from protocols.messages import Message  # noqa: E402
from safety.safety_controller import SafetyController, is_resume, is_stop, plan_digest  # noqa: E402


def make(cfg=None):
    lines = []
    bus = build(cfg or load_config(), say=lambda w, t: lines.append((w, t)), log=False)
    return bus, lines


def executed(bus):
    return bus.agents["execution"].backend.executed


class TestStopWords(unittest.TestCase):
    def test_exact_and_similar_words_stop(self):
        for t in ["basta", "Pasta!", "ODITO BASTA", "stop", "stob", "fermati", "arrête", "توقف"]:
            self.assertTrue(is_stop(t), t)

    def test_normal_sentences_do_not_stop(self):
        for t in ["voglio bere", "ciao, come stai?", "hai trovato il bicchiere?", "sì", "grazie", "ho sete"]:
            self.assertFalse(is_stop(t), t)

    def test_resume_words(self):
        self.assertTrue(is_resume("ok, riprendi"))
        self.assertFalse(is_resume("voglio bere"))


class TestLatch(unittest.TestCase):
    def test_stop_locks_until_resume(self):
        bus, _ = make()
        self.assertEqual(user_says(bus, "Pasta!").payload["status"], "stopped")   # Whisper ha sbagliato
        r = user_says(bus, "voglio bere")
        self.assertEqual(r.payload["step"], "safety")
        self.assertIn("emergency stop", r.payload["reason"])
        self.assertEqual(executed(bus), [])
        self.assertEqual(user_says(bus, "riprendi").payload["status"], "resumed")
        self.assertEqual(user_says(bus, "voglio bere").payload["status"], "done")

    def test_locked_message_is_friendly(self):
        spoken = []
        bus = build(load_config(), say=lambda w, t: spoken.append(t), log=False)
        user_says(bus, "basta", "it")
        user_says(bus, "voglio bere", "it")
        self.assertEqual(spoken[-1], "Sono fermo per sicurezza. Dimmi riprendi quando vuoi continuare.")


class TestCooldown(unittest.TestCase):
    def test_no_second_task_without_explicit_request(self):
        t = [1000.0]
        bus, _ = make()
        bus.agents["orchestrator"].safety.clock = lambda: t[0]
        user_says(bus, "voglio bere")
        send = lambda explicit: bus.send(Message("brain", "orchestrator", "start_task",
                                                 {"task": "drink_water", "explicit": explicit}))
        r = send(False)                                   # es. "sì" a una domanda ambigua dell'LLM
        self.assertEqual(r.payload["step"], "safety")
        self.assertIn("just completed", r.payload["reason"])
        self.assertEqual(send(True).payload["status"], "done")   # "voglio bere ancora"
        t[0] += 60
        self.assertEqual(send(False).payload["status"], "done")  # dopo il cooldown va bene


class TestPlanChecks(unittest.TestCase):
    def test_below_table_is_rejected(self):
        cfg = copy.deepcopy(load_config())
        cfg["scene"]["objects"]["glass"]["position_m"] = [0.20, -0.10, -0.05]
        bus, _ = make(cfg)
        r = user_says(bus, "voglio bere")
        self.assertEqual(r.payload["step"], "safety")
        self.assertIn("height", r.payload["reason"])
        self.assertEqual(executed(bus), [])

    def test_joint_limits(self):
        s = SafetyController(load_config()["safety"])
        ok, _, _ = s.check_plan([{"name": "a", "xyz": None, "joints": {"elbow_flex": 1.0}}])
        self.assertTrue(ok)
        ok, why, _ = s.check_plan([{"name": "a", "xyz": None, "joints": {"elbow_flex": 1.56}}])
        self.assertFalse(ok)           # 1.5708 - margine 0.05 = 1.5208
        self.assertIn("elbow_flex", why)
        ok, why, _ = s.check_plan([{"name": "a", "xyz": None, "joints": {"gomito": 0.0}}])
        self.assertIn("unknown joint", why)

    def test_execution_refuses_unapproved_or_modified_plan(self):
        bus, _ = make()
        wps = [{"name": "p", "xyz": [0.2, 0.0, 0.1], "gripper": "open"}]
        r = bus.send(Message("x", "execution", "execute", {"waypoints": wps}))
        self.assertFalse(r.ok)
        self.assertIn("unauthorized sender", r.error)
        r = bus.send(Message("orchestrator", "execution", "execute", {"waypoints": wps}))
        self.assertFalse(r.ok)
        self.assertIn("not approved", r.error)
        token = plan_digest(wps)
        wps2 = [{"name": "p", "xyz": [0.2, 0.0, 0.3], "gripper": "open"}]        # modificato dopo
        r = bus.send(Message("orchestrator", "execution", "execute", {"waypoints": wps2, "safety_token": token}))
        self.assertFalse(r.ok)
        self.assertEqual(executed(bus), [])

    def test_execution_refuses_while_locked(self):
        bus, _ = make()
        s = bus.agents["orchestrator"].safety
        wps = [{"name": "p", "xyz": [0.2, 0.0, 0.1], "gripper": "open"}]
        ok, _, token = s.check_plan(wps)
        s.estop()
        r = bus.send(Message("orchestrator", "execution", "execute", {"waypoints": wps, "safety_token": token}))
        self.assertFalse(r.ok)
        self.assertIn("emergency stop", r.error)

    def test_events_are_logged(self):
        bus, _ = make()
        user_says(bus, "voglio bere")
        rules = [e["rule"] for e in bus.agents["orchestrator"].safety.events]
        self.assertEqual(rules, ["task", "plan", "R8_collision", "R9_confirmation", "R10_verify"])


if __name__ == "__main__":
    unittest.main()
