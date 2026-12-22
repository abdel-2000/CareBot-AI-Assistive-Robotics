"""Test V2.1: Whisper limitato alle lingue ammesse (modello finto, niente download)."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from voice.stt import WhisperSTT  # noqa: E402


class FakeModel:
    """Senza lingua forzata 'sente' spagnolo; con lingua forzata restituisce il testo giusto."""
    def __init__(self):
        self.calls = []

    def transcribe(self, path, language=None, **kw):
        self.calls.append(language)
        probs = [("es", 0.95), ("it", 0.04), ("pt", 0.01)]
        text = {"it": "Ok, sto aspettando."}.get(language, "Ok, estoy hospitando.")
        info = SimpleNamespace(language=language or "es", language_probability=0.95,
                               duration=4.0, all_language_probs=probs)
        return iter([SimpleNamespace(text=text)]), info


def fake_stt():
    stt = WhisperSTT.__new__(WhisperSTT)  # salta il caricamento del modello vero
    stt.model = FakeModel()
    return stt


class TestAllowedLanguages(unittest.TestCase):
    def test_spanish_is_redone_in_italian(self):
        stt = fake_stt()
        tr = stt.transcribe("x.wav", allowed=["it", "en", "fr", "ar"])
        self.assertEqual(tr.lang, "it")
        self.assertEqual(tr.text, "Ok, sto aspettando.")
        self.assertEqual(stt.model.calls, [None, "it"])

    def test_without_allowed_keeps_whisper_choice(self):
        stt = fake_stt()
        tr = stt.transcribe("x.wav")
        self.assertEqual(tr.lang, "es")
        self.assertEqual(stt.model.calls, [None])


    def test_low_confidence_english_is_redone_in_italian(self):
        stt = fake_stt()
        stt.model.transcribe = lambda path, language=None, **kw: (
            iter([SimpleNamespace(text="ho la bocca secca" if language == "it" else "or la bocassette")]),
            SimpleNamespace(language=language or "en", language_probability=0.235, duration=4.0,
                            all_language_probs=[("en", 0.235), ("it", 0.21)]))
        tr = stt.transcribe("x.wav", allowed=["it", "en", "fr", "ar"], preferred="it", min_prob=0.6)
        self.assertEqual((tr.lang, tr.text), ("it", "ho la bocca secca"))
        self.assertTrue(tr.retried)

    def test_quality_from_segments(self):
        from voice.stt import _quality
        good = [SimpleNamespace(start=0, end=2, avg_logprob=-0.2, no_speech_prob=0.01)]
        noise = [SimpleNamespace(start=0, end=1, avg_logprob=-1.6, no_speech_prob=0.7)]
        self.assertEqual(_quality(good), (-0.2, 0.01))
        self.assertEqual(_quality(noise), (-1.6, 0.7))
        self.assertEqual(_quality([]), (-9.0, 1.0))

    def test_confident_english_is_kept(self):
        stt = fake_stt()
        stt.model.transcribe = lambda path, language=None, **kw: (
            iter([SimpleNamespace(text="I am thirsty")]),
            SimpleNamespace(language=language or "en", language_probability=0.95, duration=4.0,
                            all_language_probs=[("en", 0.95)]))
        tr = stt.transcribe("x.wav", allowed=["it", "en"], preferred="it", min_prob=0.6)
        self.assertEqual((tr.lang, tr.text), ("en", "I am thirsty"))


if __name__ == "__main__":
    unittest.main()
