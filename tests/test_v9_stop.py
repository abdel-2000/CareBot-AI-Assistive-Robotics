"""Test V9: STOP DURANTE IL MOVIMENTO (tastiera, voce) + R15 posizione di partenza.

Esecuzione:  ~/carebot_venv/bin/python -m unittest tests.test_v9_stop -v
"""
import copy
import os
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from carebot import build, load_config, make_backend, make_kinematics, user_says  # noqa: E402
from safety.stop_monitor import ConditionStop, KeyboardStop, StopMonitor, VoiceStop  # noqa: E402
from backends.dry_run_backend import DryRunBackend  # noqa: E402

try:
    import mujoco  # noqa: F401
    import scipy  # noqa: F401
    HAVE_MJ = True
    MJ_OK = mujoco.__version__.startswith("3.17")
except ImportError:
    HAVE_MJ = MJ_OK = False
SCENE = os.path.expanduser(os.environ.get("CAREBOT_SCENE_XML", load_config()["motion"]["scene_xml"]))
READY = HAVE_MJ and os.path.exists(SCENE)


def cfg():
    c = copy.deepcopy(load_config())
    c["motion"]["scene_xml"] = SCENE
    c["safety"]["require_confirmation"] = False
    return c


class FakeSafety:
    def __init__(self):
        self.latched, self.reasons = False, []

    def estop(self, reason):
        self.latched = True
        self.reasons.append(reason)


class FakeBackend:
    def __init__(self):
        self.stops = 0

    def stop(self):
        self.stops += 1


class Monitor(unittest.TestCase):
    def test_trigger_once_only_while_active(self):
        s, b = FakeSafety(), FakeBackend()
        m = StopMonitor(s, b, verbose=False, grace_s=0.0)
        m.trigger("x")                       # non attivo: ignorato (nessun movimento in corso)
        self.assertFalse(s.latched)
        m.start()
        m.trigger("tastiera")
        m.trigger("voce")                    # il secondo non cambia niente
        m.stop()
        self.assertTrue(s.latched)
        self.assertEqual(b.stops, 1)
        self.assertEqual(m.triggered["source"], "tastiera")

    def test_backend_stopped_before_lock(self):
        order = []
        s, b = FakeSafety(), FakeBackend()
        s.estop = lambda r: order.append("safety")
        b.stop = lambda: order.append("backend")
        m = StopMonitor(s, b, verbose=False, grace_s=0.0)
        m.start()
        m.trigger("t")
        m.stop()
        self.assertEqual(order, ["backend", "safety"])     # prima si ferma il braccio


class Keyboard(unittest.TestCase):
    def test_any_key_stops_without_enter(self):
        master, slave = os.openpty()
        stream = os.fdopen(slave, "rb", buffering=0)
        s = FakeSafety()
        m = StopMonitor(s, FakeBackend(), [KeyboardStop(stream)], verbose=False, grace_s=0.0)
        m.start()
        os.write(master, b"x")                          # un tasto, niente INVIO
        for _ in range(200):
            if m.triggered:
                break
            time.sleep(0.005)
        m.stop()
        self.assertTrue(s.latched)
        self.assertEqual(m.triggered["source"], "tastiera")
        import termios
        self.assertTrue(termios.tcgetattr(slave)[3] & termios.ICANON)   # terminale rimesso com'era
        os.close(master)
        stream.close()

    def test_v901_letters_after_stop_are_thrown_away(self):
        """Scrivendo "basta": la 'b' ferma, "asta" NON deve finire nel prompt successivo."""
        import select
        master, slave = os.openpty()
        stream = os.fdopen(slave, "rb", buffering=0)
        m = StopMonitor(FakeSafety(), FakeBackend(), [KeyboardStop(stream)], verbose=False, grace_s=0.5)
        m.start()
        import termios
        self.assertFalse(termios.tcgetattr(slave)[3] & termios.ECHO)    # niente eco durante il movimento
        os.write(master, b"b")
        for _ in range(200):
            if m.triggered:
                break
            time.sleep(0.005)
        stopper = __import__("threading").Thread(target=m.stop)   # come l'Execution Agent: finisce subito
        stopper.start()
        time.sleep(0.2)
        os.write(master, b"asta")                        # arriva DOPO la fine del movimento, entro 0,5 s
        stopper.join()
        self.assertEqual(m.triggered["detail"], "b")
        r, _, _ = select.select([slave], [], [], 0.05)
        self.assertEqual(r, [])                           # niente da leggere: "asta" buttato via
        self.assertTrue(termios.tcgetattr(slave)[3] & termios.ECHO)     # eco rimesso dopo
        os.close(master)
        stream.close()

    def test_no_tty_no_crash(self):
        import io
        k = KeyboardStop(io.BytesIO())
        self.assertFalse(k.available())
        m = StopMonitor(FakeSafety(), FakeBackend(), [k], verbose=False, grace_s=0.0)
        m.start()
        m.stop()


class FakeSTT:
    def __init__(self, texts):
        self.texts = list(texts)
        self.calls = 0

    def quick(self, audio, language=None, prompt=None):
        self.calls += 1
        self.prompts = getattr(self, "prompts", []) + [prompt]
        self.langs = getattr(self, "langs", []) + [language]
        if not self.texts:
            return {"text": "", "lang": "it", "avg_logprob": -2.0, "no_speech_prob": 0.9}
        t = self.texts.pop(0)
        if t == "ERR":
            raise RuntimeError("whisper")
        if isinstance(t, tuple):                 # (testo, rumore, qualità[, lingua])
            text, ns, lp, lg = (t + (-0.3, "it"))[:4] if len(t) == 2 else (t + ("it",))[:4]
            return {"text": text, "lang": lg if language is None else language, "avg_logprob": lp,
                    "no_speech_prob": ns}
        return {"text": t, "lang": "it", "avg_logprob": -0.3, "no_speech_prob": 0.1}


class FakeStream:
    """Microfono finto: volume fisso (forte = qualcuno parla), oppure errore."""

    def __init__(self, level=3000, error=""):
        import numpy as np
        self.level, self.error_msg, self.error = level, error, ""
        self.np = np

    def start(self):
        self.error = self.error_msg

    def window(self, seconds):
        n = int(seconds * 16000)
        return (self.np.ones(n) * self.level).astype(self.np.int16)

    def stop(self):
        pass


class Voice(unittest.TestCase):
    def run_voice(self, texts, wait=1.0, level=3000, error=""):
        s = FakeSafety()
        logs = []
        v = VoiceStop(FakeSTT(texts), {"languages": ["it"], "stop_min_rms": 400}, hop_s=0.005,
                      stream=FakeStream(level, error), log=logs.append, verbose=True)
        m = StopMonitor(s, FakeBackend(), [v], verbose=False, grace_s=0.0)
        m.start()
        t0 = time.time()
        while not m.triggered and time.time() - t0 < wait:
            time.sleep(0.005)
        m.stop()
        return s, m, v, logs

    def test_basta_stops(self):
        s, m, v, _ = self.run_voice(["", "porta piano", "basta!"])
        self.assertTrue(s.latched)
        self.assertEqual(m.triggered["source"], "voce")
        self.assertEqual(m.triggered["detail"], "basta!")

    def test_pasta_misheard_still_stops(self):
        s, m, _, _ = self.run_voice(["Pasta."])
        self.assertTrue(s.latched)

    def test_other_words_do_not_stop(self):
        s, m, v, _ = self.run_voice(["voglio bere", "grazie", "sì"], wait=0.2)
        self.assertFalse(s.latched)

    def test_whisper_error_is_survived(self):
        s, m, v, _ = self.run_voice(["ERR", "stop"])
        self.assertTrue(s.latched)
        self.assertTrue(any("errore" in h for h in v.heard))

    def test_silence_does_not_call_whisper(self):
        s, m, v, _ = self.run_voice(["basta"], wait=0.2, level=50)     # volume sotto soglia
        self.assertFalse(s.latched)
        self.assertEqual(v.stt.calls, 0)

    def test_noise_judged_by_whisper_is_ignored(self):
        s, m, v, _ = self.run_voice([("basta", 0.9)], wait=0.2)         # "basta" inventato sul rumore
        self.assertFalse(s.latched)

    def test_v903_no_prompt_and_no_forced_language(self):
        """V9.0.3: nessun suggerimento di parole e lingua scelta da Whisper (niente 'Basta.' inventato)."""
        s, m, v, _ = self.run_voice(["مرحبا كيف حالك"], wait=0.1)
        self.assertFalse(s.latched)
        self.assertTrue(all(p is None for p in v.stt.prompts))
        self.assertTrue(all(lg is None for lg in v.stt.langs))

    def test_v903_uncertain_stop_needs_confirmation(self):
        s, m, v, _ = self.run_voice([("Basta.", 0.24, -1.1), "che bello", "ancora"], wait=0.2)   # una volta, incerta
        self.assertFalse(s.latched)

    def test_v903_uncertain_stop_confirmed_twice(self):
        s, m, v, _ = self.run_voice([("Basta.", 0.3, -1.1), ("basta", 0.3, -0.9)])
        self.assertTrue(s.latched)

    def test_v903_arabic_stop_word(self):
        s, m, v, _ = self.run_voice(["توقف"])
        self.assertTrue(s.latched)

    def test_v904_saturated_microphone_is_said(self):
        s, m, v, logs = self.run_voice(["ciao"], wait=0.1, level=32767)
        self.assertTrue(any("SATURATO" in x for x in logs))
        self.assertTrue(v.times)                                      # il tempo di Whisper viene misurato

    def test_v905_cyrillic_and_japanese_basta(self):
        from safety.safety_controller import is_stop
        self.assertTrue(is_stop("Баста!"))
        self.assertTrue(is_stop("バスターのニバスター"))
        self.assertTrue(is_stop("vasta."))
        self.assertFalse(is_stop("Ciao, caribotte!"))
        self.assertFalse(is_stop("Thanks for watching."))

    def test_v905_strange_language_is_heard_again_in_italian(self):
        """Whisper dice [ru] 'Привет' -> lingua non ammessa -> riascolto in italiano -> 'basta' = STOP."""
        stt = FakeSTT([("Привет", 0.1, -0.5, "ru"), ("basta", 0.1, -0.4, "it")])
        s = FakeSafety()
        v = VoiceStop(stt, {"languages": ["it", "en", "fr", "ar"], "preferred_lang": "it", "stop_min_rms": 400},
                      hop_s=0.005, stream=FakeStream(3000), log=lambda *_: None)
        m = StopMonitor(s, FakeBackend(), [v], verbose=False, grace_s=0.0)
        m.start()
        t0 = time.time()
        while not m.triggered and time.time() - t0 < 1.0:
            time.sleep(0.005)
        m.stop()
        self.assertTrue(s.latched)
        self.assertEqual(stt.langs[:2], [None, "it"])

    def test_v905_model_folder_inside_project(self):
        from voice.stt import resolve_model
        root = Path("/tmp/carebot_v905_root")
        (root / "models" / "whisper-base").mkdir(parents=True, exist_ok=True)
        self.assertEqual(resolve_model("models/whisper-base", root), str(root / "models" / "whisper-base"))
        self.assertEqual(resolve_model("base", root), "base")
        self.assertEqual(resolve_model("models/manca", root), "models/manca")

    def test_broken_microphone_is_said(self):
        s, m, v, logs = self.run_voice([], wait=0.2, error="audio open error: Device or resource busy")
        self.assertTrue(any("MICROFONO NON FUNZIONA" in x for x in logs))


class DryRunStop(unittest.TestCase):
    def test_stop_halfway_in_dry_run(self):
        c = cfg()
        be = DryRunBackend()
        bus = build(c, log=False, say=lambda *a: None, backend=be,
                    kinematics=make_kinematics(c) if READY else None)
        safety = bus.agents["orchestrator"].safety
        bus.agents["execution"].monitor = StopMonitor(safety, be, [ConditionStop(lambda: len(be.executed) >= 5)],
                                                      verbose=False, grace_s=0.0)
        slow = be.run_step

        def run_step(wp):
            time.sleep(0.01)                       # passi "lenti" per dare tempo al thread
            return slow(wp)
        be.run_step = run_step
        r = user_says(bus, "voglio bere", "it").payload
        self.assertEqual(r["status"], "failed")
        self.assertTrue(r["reason"].startswith("stopped during motion by test"), r)
        self.assertLess(len(be.executed), 10)
        self.assertTrue(safety.latched)


@unittest.skipUnless(READY, "MuJoCo/scipy o scena mancanti")
@unittest.skipUnless(MJ_OK, "fisica testata solo con MuJoCo 3.17.0 (requirements.txt)")
class MuJoCoStopNearFace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        c = cfg()
        cls.be = make_backend("mujoco", False, c)
        cls.spoken = []
        cls.bus = build(c, log=False, say=lambda w, t: cls.spoken.append(t) if w == "Conversation Agent" else None,
                        kinematics=make_kinematics(c), backend=cls.be)
        cls.safety = cls.bus.agents["orchestrator"].safety
        cls.bus.agents["execution"].monitor = StopMonitor(
            cls.safety, cls.be, [ConditionStop(lambda: "near_mouth" in cls.be.executed, "test")], verbose=False, grace_s=0.0)
        cls.r = user_says(cls.bus, "voglio bere", "it").payload
        cls.latched_after_stop = cls.safety.latched
        cls.said_after_stop = cls.spoken[-1]

    def test_stopped_while_approaching_the_lip(self):
        self.assertEqual(self.r["status"], "failed")
        self.assertIn("stopped during motion", self.r["reason"])
        self.assertIn("near_mouth", self.be.executed)
        self.assertNotIn("touch_lip", self.be.executed)            # non arriva al labbro
        self.assertTrue(self.latched_after_stop)
        self.assertIn("Mi sono fermato subito", self.said_after_stop)

    def test_arm_really_holds_still_and_keeps_the_glass(self):
        info = self.be.stop_info
        self.assertLess(info["drift_after_stop_mm"], 5.0, info)
        self.assertLess(info["glass_in_gripper_mm"], 20.0, info)   # il bicchiere non cade
        self.assertLess(self.be.lip_compression(), 0.001)
        self.assertEqual(self.be.face_touched(), "")

    def test_r15_no_new_task_until_safe_return(self):
        user_says(self.bus, "riprendi", "it")
        self.assertFalse(self.safety.latched)
        n = len(self.be.executed)
        r = user_says(self.bus, "voglio bere", "it").payload
        self.assertEqual(r["status"], "failed")
        self.assertIn("robot not at home", r["reason"])
        self.assertEqual(len(self.be.executed), n)                  # niente si muove
        self.assertTrue(any(e["rule"] == "R15_start_pose" for e in self.safety.events))


if __name__ == "__main__":
    unittest.main()
