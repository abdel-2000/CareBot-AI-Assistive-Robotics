"""Test V3: percezione dalla scena (worker finto: niente MuJoCo, niente YOLOE)."""
import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from carebot import build, load_config, user_says  # noqa: E402
import carebot  # noqa: E402
# i test delle versioni precedenti non usano la conferma dell'utente (R9): la provano i test V6.1
carebot.CONFIG_OVERRIDES["safety"] = {"require_confirmation": False}
from vision.scene_client import SceneClient  # noqa: E402

SCENE = {
    "ok": True, "source": "yoloe+mujoco", "frame": "robot_base", "image": "/tmp/x.png",
    "objects": [
        {"label": "wine", "content": "vino", "confidence": 0.90, "position_m": [0.008, -0.402, 0.045], "error_mm": 2.0},
        {"label": "water", "content": "acqua", "confidence": 0.60, "position_m": [0.0, -0.300, 0.045], "error_mm": 3.3},
        {"label": "juice", "content": "succo", "confidence": 0.38, "position_m": [0.127, -0.272, 0.045], "error_mm": 4.0},
    ],
    "mouth_position_m": [0.046, 0.263, 0.285], "mouth_source": "mujoco_site_labbro",
}


def runner_for(data, calls):
    def run(cmd):
        calls.append(cmd)
        return "ultralytics log...\nCAREBOT_JSON:" + json.dumps(data) + "\n"
    return run


def make(data=SCENE):
    calls, lines = [], []
    client = SceneClient("/fake/python", "~/so101_bere_v4", runner=runner_for(data, calls))
    bus = build(load_config(), say=lambda w, t: lines.append((w, t)), log=False, scene_client=client)
    return bus, lines, calls


class TestPerceptionV3(unittest.TestCase):
    def test_picks_water_never_wine(self):
        bus, lines, calls = make()
        report = user_says(bus, "voglio bere")
        self.assertEqual(report.payload["status"], "done")
        res = [m for m in bus.history if m.intent == "object_result"][-1]
        self.assertEqual(res.payload["position_m"], [0.0, -0.300, 0.045])
        self.assertIn(("Perception Agent", "Glass of water found (confidence 0.60, error 3.3 mm)."), lines)

    def test_one_photo_per_task(self):
        bus, _, calls = make()
        user_says(bus, "voglio bere")
        self.assertEqual(len(calls), 1)   # Perception e Human Tracking usano la stessa foto
        user_says(bus, "voglio bere")
        self.assertEqual(len(calls), 2)   # nuovo compito = nuova foto

    def test_mouth_from_scene(self):
        bus, _, _ = make()
        user_says(bus, "voglio bere")
        res = [m for m in bus.history if m.intent == "mouth_result"][-1]
        self.assertEqual(res.payload["position_m"], [0.046, 0.263, 0.285])

    def test_only_wine_aborts_without_moving(self):
        data = copy.deepcopy(SCENE)
        data["objects"] = [o for o in data["objects"] if o["content"] != "acqua"]
        bus, _, _ = make(data)
        report = user_says(bus, "voglio bere")
        self.assertEqual(report.payload["step"], "perception")
        self.assertIn("no glass of water", report.payload["reason"])
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_low_confidence_water_is_rejected(self):
        data = copy.deepcopy(SCENE)
        data["objects"][1]["confidence"] = 0.10
        bus, _, _ = make(data)
        self.assertEqual(user_says(bus, "voglio bere").payload["status"], "failed")

    def test_worker_error_is_reported(self):
        bus, _, _ = make({"ok": False, "error": "scena non trovata"})
        report = user_says(bus, "voglio bere")
        self.assertEqual(report.payload["step"], "perception")
        self.assertIn("scena non trovata", report.payload["reason"])

    def test_missing_python_is_reported(self):
        client = SceneClient("/non/esiste/python", "~/so101_bere_v4")
        bus = build(load_config(), say=lambda w, t: None, log=False, scene_client=client)
        report = user_says(bus, "voglio bere")
        self.assertIn("non trovato", report.payload["reason"])


    def test_egl_is_set_and_rospath_removed(self):
        import os
        old = os.environ.pop("MUJOCO_GL", None)
        os.environ["PYTHONPATH"] = "/opt/ros/humble/lib"
        try:
            env = SceneClient("/fake/python", "~/so101_bere_v4").environment()
            self.assertEqual(env["MUJOCO_GL"], "egl")
            self.assertNotIn("PYTHONPATH", env)
        finally:
            os.environ.pop("PYTHONPATH", None)
            if old is not None:
                os.environ["MUJOCO_GL"] = old

    def test_crash_message_mentions_mujoco_gl(self):
        import sys as _sys
        client = SceneClient(_sys.executable, "~/so101_bere_v4", mujoco_gl="egl")
        client.command = lambda: [_sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGSEGV)"]
        bus = build(load_config(), say=lambda w, t: None, log=False, scene_client=client)
        report = user_says(bus, "voglio bere")
        self.assertIn("MUJOCO_GL", report.payload["reason"])


if __name__ == "__main__":
    unittest.main()
