"""Test V1 (solo libreria standard).

Esecuzione:  ~/carebot_venv/bin/python -m unittest discover -s tests -v
"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from carebot import build, load_config, user_says  # noqa: E402
import carebot  # noqa: E402
# i test delle versioni precedenti non usano la conferma dell'utente (R9): la provano i test V6.1
carebot.CONFIG_OVERRIDES["safety"] = {"require_confirmation": False}

EXPECTED = [
    ("Conversation Agent", "Request understood."),
    ("Orchestrator Agent", "Starting drinking task."),
    ("Perception Agent", "Searching for the glass."),
    ("Human Tracking Agent", "Target position detected."),
    ("Motion Agent", "Calculating trajectory."),
    ("Robot Execution Agent", None),  # testo dipende dal backend
    ("Digital Twin Agent", "Updating robot state."),
    ("Conversation Agent", "You had 2 sips. I put the glass back."),
]


def make(cfg=None):
    lines = []
    bus = build(cfg, say=lambda who, text: lines.append((who, text)), log=False)
    return bus, lines


class TestCareBotV1(unittest.TestCase):
    def test_full_sequence_english(self):
        bus, lines = make()
        report = user_says(bus, "I would like some water.")
        self.assertEqual(report.payload["status"], "done")
        self.assertEqual([w for w, _ in lines], [w for w, _ in EXPECTED])
        for (who, text), (ew, et) in zip(lines, EXPECTED):
            if et is not None:
                self.assertEqual(text, et, who)

    def test_italian_and_french(self):
        for text in ("Vorrei un po' d'acqua", "Je voudrais boire"):
            bus, _ = make()
            self.assertEqual(user_says(bus, text).payload["status"], "done", text)

    def test_unknown_request_does_not_move_robot(self):
        bus, _ = make()
        report = user_says(bus, "What time is it?")
        self.assertEqual(report.payload["status"], "ignored")
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_glass_missing_aborts(self):
        cfg = copy.deepcopy(load_config())
        cfg["scene"]["objects"] = {}
        bus, lines = make(cfg)
        report = user_says(bus, "water please")
        self.assertEqual(report.payload["status"], "failed")
        self.assertEqual(report.payload["step"], "perception")
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_unreliable_mouth_aborts(self):
        cfg = copy.deepcopy(load_config())
        cfg["scene"]["person"]["reliability"] = 0.3
        bus, _ = make(cfg)
        report = user_says(bus, "water please")
        self.assertEqual(report.payload["step"], "human_tracking")

    def test_out_of_reach_aborts(self):
        cfg = copy.deepcopy(load_config())
        cfg["scene"]["person"]["mouth_position_m"] = [0.6, 0.0, 0.4]
        bus, _ = make(cfg)
        report = user_says(bus, "water please")
        self.assertEqual(report.payload["step"], "motion")
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_twin_counts_tasks(self):
        bus, _ = make()
        user_says(bus, "water")
        user_says(bus, "water")
        self.assertEqual(bus.agents["digital_twin"].state["tasks_done"], 2)

    def test_stop(self):
        bus, lines = make()
        report = user_says(bus, "stop")
        self.assertEqual(report.payload["status"], "stopped")
        self.assertTrue(bus.agents["execution"].backend.stopped)


if __name__ == "__main__":
    unittest.main()
