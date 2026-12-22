"""Registrazione e riproduzione audio con gli strumenti di Ubuntu (arecord / aplay).

Nessun pacchetto Python in più: usiamo ALSA, già installato.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def check_tools() -> list[str]:
    """Restituisce i programmi mancanti (lista vuota = tutto ok)."""
    return [t for t in ("arecord", "aplay") if shutil.which(t) is None]


def record_wav(path: Path, seconds: int = 4, device: str = "default") -> Path:
    """Registra dal microfono: 16 kHz, mono, 16 bit (il formato ideale per Whisper)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["arecord", "-q", "-D", device, "-f", "S16_LE", "-r", "16000", "-c", "1",
         "-d", str(int(seconds)), str(path)],
        check=True,
    )
    return path


def play_wav(path: Path) -> None:
    subprocess.run(["aplay", "-q", str(path)], check=True)
