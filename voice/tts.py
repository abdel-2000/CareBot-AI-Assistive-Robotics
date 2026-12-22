"""Text-to-speech con Piper (testo -> voce), una voce per lingua.

Le voci (.onnx + .onnx.json) vanno scaricate una volta in models/piper/
(vedi README). Se manca la voce di una lingua, si usa quella inglese;
se non ce n'è nessuna, il testo viene solo stampato.
"""
from __future__ import annotations

import tempfile
import wave
from pathlib import Path

from voice.audio import play_wav

DEFAULT_VOICES = {
    "en": "en_US-lessac-medium",
    "it": "it_IT-paola-medium",
    "fr": "fr_FR-siwis-medium",
    "ar": "ar_JO-kareem-medium",
}


def _piper_voice_class():
    try:
        from piper_tts import PiperVoice  # piper-tts >= 1.4
    except ImportError:
        try:
            from piper import PiperVoice
        except ImportError as exc:
            raise RuntimeError(
                "piper-tts non installato: ~/carebot_venv/bin/pip install -r requirements.txt"
            ) from exc
    return PiperVoice


class PiperTTS:
    def __init__(self, voices_dir: Path, voices: dict[str, str] | None = None, play: bool = True):
        self.voices_dir = Path(voices_dir).expanduser()
        self.names = voices or DEFAULT_VOICES
        self.play = play
        self._cache: dict[str, object] = {}
        self._cls = _piper_voice_class()

    def available(self) -> dict[str, bool]:
        return {lang: (self.voices_dir / f"{name}.onnx").exists() for lang, name in self.names.items()}

    def _voice(self, lang: str):
        if lang not in self.names or not (self.voices_dir / f"{self.names[lang]}.onnx").exists():
            lang = "en"
        if lang not in self._cache:
            model = self.voices_dir / f"{self.names[lang]}.onnx"
            if not model.exists():
                return None
            self._cache[lang] = self._cls.load(model)
        return self._cache[lang]

    def synthesize(self, text: str, lang: str, out_wav: Path) -> bool:
        voice = self._voice(lang)
        if voice is None:
            return False
        with wave.open(str(out_wav), "wb") as wf:
            voice.synthesize_wav(text, wf)
        return True

    def speak(self, text: str, lang: str = "en") -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "reply.wav"
            if not self.synthesize(text, lang, out):
                print(f"    [voce non disponibile per '{lang}': solo testo]")
                return
            if self.play:
                play_wav(out)
