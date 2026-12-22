"""Test V2: lingue e voce (senza microfono, senza modelli: tutto finto).

Esecuzione:  ~/carebot_venv/bin/python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.conversation_agent import match  # noqa: E402
from carebot import build, user_says  # noqa: E402
import carebot  # noqa: E402
# i test delle versioni precedenti non usano la conferma dell'utente (R9): la provano i test V6.1
carebot.CONFIG_OVERRIDES["safety"] = {"require_confirmation": False}


def make():
    lines, spoken = [], []
    bus = build(say=lambda who, text: lines.append((who, text)), log=False,
                speaker=lambda text, lang: spoken.append((lang, text)))
    return bus, lines, spoken


class TestLanguages(unittest.TestCase):
    def test_italian_reply_in_italian(self):
        bus, _, spoken = make()
        report = user_says(bus, "Vorrei un po' d'acqua")
        self.assertEqual(report.payload["status"], "done")
        self.assertEqual(spoken, [("it", "Ho capito, arrivo."), ("it", "Hai bevuto 2 sorsi. Ho rimesso il bicchiere al suo posto.")])

    def test_french(self):
        bus, _, spoken = make()
        user_says(bus, "Je voudrais boire de l'eau")
        self.assertEqual(spoken[-1], ("fr", "Vous avez bu 2 gorgées. J'ai remis le verre à sa place."))

    def test_arabic_script(self):
        bus, _, spoken = make()
        report = user_says(bus, "أنا عطشان، أريد الماء")
        self.assertEqual(report.payload["status"], "done")
        self.assertEqual(spoken[-1][0], "ar")

    def test_portami_il_bicchiere(self):
        self.assertEqual(match("portami il bicchiere")[0], "drink_water")

    def test_arabic_transliterated(self):
        self.assertEqual(match("ana atshan")[0], "drink_water")

    def test_italian_ma_does_not_start_robot(self):
        bus, _, _ = make()
        report = user_says(bus, "ma non adesso")
        self.assertEqual(report.payload["status"], "ignored")
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_whisper_language_wins(self):
        # Whisper dice "fr": la risposta è in francese anche se il testo è ambiguo
        bus, _, spoken = make()
        user_says(bus, "water", lang="fr")
        self.assertEqual(spoken[-1][0], "fr")

    def test_unsupported_language_falls_back_to_english(self):
        bus, _, spoken = make()
        user_says(bus, "water", lang="de")
        self.assertEqual(spoken[-1], ("en", "You had 2 sips. I put the glass back."))

    def test_stop_in_arabic(self):
        bus, _, _ = make()
        self.assertEqual(user_says(bus, "توقف").payload["status"], "stopped")

    def test_failure_message_is_spoken(self):
        bus, _, spoken = make()
        bus.agents["perception"].scene = {"objects": {}}
        user_says(bus, "acqua per favore")
        self.assertTrue(spoken[-1][1].startswith("Mi dispiace"))


if __name__ == "__main__":
    unittest.main()
