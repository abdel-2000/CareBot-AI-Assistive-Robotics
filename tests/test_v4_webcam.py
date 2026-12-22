"""Test V4: bocca dalla webcam (misure finte; un test usa un vero socket UDP locale)."""
import json
import socket
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backends.dry_run_backend import DryRunBackend  # noqa: E402
from carebot import build, load_config, user_says  # noqa: E402
import carebot  # noqa: E402
# i test delle versioni precedenti non usano la conferma dell'utente (R9): la provano i test V6.1
carebot.CONFIG_OVERRIDES["safety"] = {"require_confirmation": False}
from vision.mouth_udp import MouthUDPListener  # noqa: E402

GOOD = {"valida": True, "stato": "VALIDA", "affidabilita": 0.86, "bocca_camera_m": [0.0, 0.05, 0.45],
        "bocca_robot_m": None, "bocca_aperta": True}


def make(listener, cfg=None):
    cfg = cfg or load_config()
    cfg["human_tracking"]["wait_s"] = 0.0          # i test non aspettano
    lines = []
    bus = build(cfg, say=lambda w, t: lines.append((w, t)), log=False, mouth_listener=listener)
    return bus, lines


def fed(msg, n):
    lis = MouthUDPListener()
    for _ in range(n):
        lis.feed(dict(msg))
    return lis


def mouth_reply(bus):
    return [m for m in bus.history if m.intent == "mouth_result"][-1]


class TestWebcamV4(unittest.TestCase):
    def test_stable_measurement_full_task(self):
        bus, lines = make(fed(GOOD, 20))
        report = user_says(bus, "voglio bere")
        self.assertEqual(report.payload["status"], "done")
        r = mouth_reply(bus).payload
        # placeholder: camera 20 cm dietro e 25 cm sopra la base, guarda verso +x
        self.assertEqual(r["position_m"], [0.25, 0.0, 0.2])
        self.assertFalse(r["calibrated"])
        self.assertIn(("Human Tracking Agent", "Target position detected. (webcam NOT calibrated)"), lines)

    def test_aruco_calibrated_position_is_used(self):
        msg = dict(GOOD, bocca_robot_m=[0.05, 0.26, 0.28])
        bus, _ = make(fed(msg, 20))
        user_says(bus, "voglio bere")
        r = mouth_reply(bus).payload
        self.assertEqual(r["position_m"], [0.05, 0.26, 0.28])
        self.assertTrue(r["calibrated"])

    def test_no_tracker_running(self):
        bus, _ = make(MouthUDPListener())
        report = user_says(bus, "voglio bere")
        self.assertEqual(report.payload["step"], "human_tracking")
        self.assertIn("no data from mouth tracker", report.payload["reason"])
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_not_stable_yet(self):
        bus, _ = make(fed(GOOD, 5))
        report = user_says(bus, "voglio bere")
        self.assertIn("not stable yet (5/15", report.payload["reason"])

    def test_invalid_resets_streak(self):
        lis = fed(GOOD, 20)
        lis.feed(dict(GOOD, valida=False, stato="INCERTA"))
        bus, _ = make(lis)
        self.assertIn("not stable", user_says(bus, "voglio bere").payload["reason"])

    def test_low_reliability(self):
        bus, _ = make(fed(dict(GOOD, affidabilita=0.5), 20))
        self.assertIn("not reliable", user_says(bus, "voglio bere").payload["reason"])

    def test_old_measurement_rejected(self):
        t = [1000.0]
        lis = MouthUDPListener(clock=lambda: t[0])
        for _ in range(20):
            lis.feed(dict(GOOD))
        t[0] += 3.0                                    # il tracker si è fermato 3 s fa
        bus, _ = make(lis)
        self.assertIn("no data", user_says(bus, "voglio bere").payload["reason"])

    def test_too_far_is_out_of_reach(self):
        bus, _ = make(fed(dict(GOOD, bocca_camera_m=[0.0, 0.05, 0.80]), 20))
        report = user_says(bus, "voglio bere")
        self.assertEqual(report.payload["step"], "motion")
        self.assertIn("out of reach", report.payload["reason"])

    def test_uncalibrated_never_moves_a_real_robot(self):
        class RealishBackend(DryRunBackend):
            name = "lerobot"
        bus, _ = make(fed(GOOD, 20))
        bus.agents["execution"].backend = RealishBackend()
        report = user_says(bus, "voglio bere")
        self.assertEqual(report.payload["status"], "failed")
        self.assertIn("not calibrated", report.payload["reason"])
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_real_udp_socket(self):
        lis = MouthUDPListener("127.0.0.1", 0)
        lis.start()
        port = lis._sock.getsockname()[1]
        out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            for _ in range(16):
                out.sendto(json.dumps(GOOD).encode(), ("127.0.0.1", port))
            out.sendto(b"pacchetto rotto", ("127.0.0.1", port))
            t0 = time.time()
            while lis.count < 16 and time.time() - t0 < 2:
                time.sleep(0.01)
            m, age, streak = lis.state()
            self.assertEqual(streak, 16)
            self.assertEqual(m["affidabilita"], 0.86)
        finally:
            out.close()
            lis.stop()


if __name__ == "__main__":
    unittest.main()
