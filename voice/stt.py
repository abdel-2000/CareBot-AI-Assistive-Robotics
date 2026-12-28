"""Speech-to-text con faster-whisper (voce -> testo).

Il modello viene scaricato da Hugging Face la prima volta e poi resta in cache
(~/.cache/huggingface). Default: modello "small" sulla CPU (int8), funziona
anche senza GPU.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class Transcript:
    text: str
    lang: str
    lang_prob: float
    seconds: float
    avg_logprob: float = 0.0      # qualità del testo (vicino a 0 = sicuro; < -1 = probabile rumore)
    no_speech_prob: float = 0.0   # probabilità che sia solo rumore/silenzio
    retried: bool = False         # rifatta nella lingua preferita


def _quality(segs) -> tuple[float, float]:
    if not segs:
        return -9.0, 1.0
    w = [max(1e-3, float(getattr(s, "end", 1) - getattr(s, "start", 0))) for s in segs]
    lp = sum(float(getattr(s, "avg_logprob", 0.0)) * x for s, x in zip(segs, w)) / sum(w)
    ns = max(float(getattr(s, "no_speech_prob", 0.0)) for s in segs)
    return round(lp, 3), round(ns, 3)


def resolve_model(name: str, root: Path) -> str:
    """V9.0.5: "models/whisper-base" (cartella dentro il progetto, scaricata a mano) -> percorso assoluto.
    Un nome come "small" o "base" resta un nome (download automatico da Hugging Face)."""
    p = Path(name).expanduser()
    if not p.is_absolute():
        p = root / p
    return str(p) if p.exists() else name


class WhisperSTT:
    def __init__(self, model: str = "small", device: str = "cpu", compute_type: str = "int8"):
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError(
                "faster-whisper non installato: ~/carebot_venv/bin/pip install -r requirements.txt"
            ) from exc
        self.device, self.compute_type, self.note = device, compute_type, ""
        if device == "auto":
            # V11.2.2: GPU se c'è (misurato 25/12: 0,05-0,34 s per ascolto contro 2,3-3,3 s sulla CPU),
            # altrimenti CPU. Sulla GPU servono le librerie CUDA 12 (avvia.sh le trova in ~/cuda12_libs).
            try:
                self.model = WhisperModel(model, device="cuda", compute_type="float16")
                self.device, self.compute_type = "cuda", "float16"
                return
            except Exception as exc:                       # niente GPU / librerie: si continua sulla CPU
                self.note = f"GPU non disponibile ({type(exc).__name__}: {str(exc)[:80]}) -> CPU"
                self.device, self.compute_type = "cpu", "int8"
        self.model = WhisperModel(model, device=self.device, compute_type=self.compute_type)

    def _run(self, wav: Path, language: str | None):
        segments, info = self.model.transcribe(
            str(wav), language=language, vad_filter=True, beam_size=5
        )
        segs = list(segments)                                       # qui avviene la trascrizione
        text = " ".join(s.text.strip() for s in segs).strip()
        self._last_segs = segs
        return text, info

    def transcribe(self, wav: Path, language: str | None = None,
                   allowed: list[str] | None = None,
                   preferred: str | None = None, min_prob: float = 0.0) -> Transcript:
        """allowed: lingue ammesse (es. ["it","en","fr","ar"]).
        Se Whisper sceglie un'altra lingua (es. spagnolo), si prende la lingua
        ammessa più probabile e si trascrive di nuovo forzando quella lingua."""
        text, info = self._run(wav, language)
        lang, prob = info.language, float(info.language_probability)
        retried = False
        if language is None and allowed and lang not in allowed:
            probs = dict(info.all_language_probs or [])
            best = max(allowed, key=lambda l: probs.get(l, 0.0))
            text, _ = self._run(wav, best)
            lang, prob = best, probs.get(best, 0.0)
            retried = True
        if language is None and preferred and lang != preferred and prob < min_prob:
            # Whisper è insicuro (es. "or la bocassette", en al 23%): si ritrascrive nella lingua
            # preferita dall'utente (es. italiano -> "ho la bocca secca")
            text, _ = self._run(wav, preferred)
            probs = dict(info.all_language_probs or [])
            lang, prob = preferred, probs.get(preferred, prob)
            retried = True
        lp, ns = _quality(getattr(self, "_last_segs", []))
        return Transcript(text=text, lang=lang, lang_prob=round(prob, 3),
                          seconds=round(float(info.duration), 2), avg_logprob=lp,
                          no_speech_prob=ns, retried=retried)

    def quick(self, audio, language: str | None = None, prompt: str | None = None) -> dict:
        """Per lo STOP a voce: audio = numpy float32 a 16 kHz, già in memoria.
        V9.0.3: lingua riconosciuta da Whisper (language=None) e NESSUN suggerimento di parole:
        in V9.0.2 italiano forzato + prompt "Basta. Stop." facevano inventare "Basta." su una frase araba.
        Restituisce testo, lingua, qualità (avg_logprob: vicino a 0 = sicuro) e probabilità di rumore."""
        segments, info = self.model.transcribe(audio, language=language, vad_filter=False, beam_size=1,
                                               without_timestamps=True, condition_on_previous_text=False,
                                               initial_prompt=prompt)
        segs = list(segments)
        text = " ".join(x.text.strip() for x in segs).strip()
        lp, ns = _quality(segs)
        return {"text": text, "lang": info.language, "lang_prob": round(float(info.language_probability), 3),
                "avg_logprob": lp, "no_speech_prob": ns}
