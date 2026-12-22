"""V9: STOP DURANTE IL MOVIMENTO.

Fino a V8 il programma ascoltava "basta" solo TRA un compito e l'altro: mentre il braccio si muoveva,
il programma era occupato e non leggeva né tastiera né microfono.

StopMonitor lavora IN PARALLELO (thread) solo mentre il braccio si muove:
  - KeyboardStop: QUALSIASI tasto ferma subito il braccio, senza INVIO;
  - VoiceStop:    registra pezzi brevi di audio (1,5 s) uno dopo l'altro e li passa a Whisper;
                  se sente "basta", "stop", "fermo"... (stesse parole di R1) ferma il braccio;
  - ConditionStop: per i test (ferma quando una condizione diventa vera).
Lo stop chiama il Safety Controller (blocco fino a "riprendi") e il backend (braccio fermo dov'è).
Lo stop è sempre permesso, da qualunque fonte; nessuna fonte può far ripartire il braccio.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

from safety.safety_controller import is_stop


class StopMonitor:
    def __init__(self, safety, backend=None, sources=None, verbose: bool = True, grace_s: float = 1.0):
        self.safety = safety
        self.backend = backend
        self.sources = list(sources or [])
        self.verbose = verbose
        self._lock = threading.Lock()
        self.triggered = None            # dict con fonte, motivo, tempi
        self.active = False
        self.grace_s = grace_s           # V9.0.1: dopo lo stop i tasti di questo intervallo vengono ignorati

    # chiamati dall'Execution Agent
    def start(self, backend=None) -> None:
        self.backend = backend or self.backend
        self.triggered = None
        self.active = True
        for s in self.sources:
            s.start(self)

    def stop(self) -> None:
        # V9.0.1: chi ha scritto "basta" sulla tastiera: la 'b' ha fermato il braccio, il resto della parola
        # arriva nei millisecondi dopo. Per grace_s secondi la tastiera resta "nostra" e i tasti vengono buttati.
        if self.triggered is not None:
            wait = self.grace_s - (time.time() - self.triggered["wall_t"])
            if wait > 0:
                time.sleep(wait)
        self.active = False
        for s in self.sources:
            s.stop()

    # chiamato dalle fonti (thread)
    def trigger(self, source: str, detail: str = "") -> None:
        with self._lock:
            if self.triggered is not None or not self.active:
                return
            clock = getattr(self.backend, "clock", None)
            self.triggered = {"source": source, "detail": detail, "wall_t": time.time(),
                              "backend_t": clock() if clock else None}
        if self.backend is not None:
            self.backend.stop()                                   # prima il braccio...
        self.safety.estop(f"stop during motion ({source}{': ' + detail if detail else ''})")   # ...poi il blocco
        if self.verbose:
            print(f"\n🛑 STOP ({source}{': ' + detail if detail else ''}) — braccio fermo. Per sbloccare: 'riprendi'.\n",
                  flush=True)


class KeyboardStop:
    """Qualsiasi tasto = STOP, senza INVIO. Funziona solo in un terminale vero (tty)."""

    def __init__(self, stream=None):
        self.stream = stream or sys.stdin
        self._run = False
        self._th = None
        self._old = None

    def available(self) -> bool:
        try:
            return self.stream.isatty()
        except Exception:
            return False

    def start(self, monitor: StopMonitor) -> None:
        if not self.available():
            return
        import termios
        import tty
        fd = self.stream.fileno()
        self._old = termios.tcgetattr(fd)
        tty.setcbreak(fd)                        # un tasto alla volta, senza INVIO
        a = termios.tcgetattr(fd)
        a[3] &= ~termios.ECHO                    # V9.0.1: i tasti premuti durante il moto non si stampano
        termios.tcsetattr(fd, termios.TCSANOW, a)
        self._run = True

        def loop():
            import select
            while self._run:
                r, _, _ = select.select([fd], [], [], 0.05)
                if r:
                    ch = os.read(fd, 16)
                    if ch:
                        monitor.trigger("tastiera", repr(ch.decode(errors="replace"))[1:-1])

        self._th = threading.Thread(target=loop, daemon=True)
        self._th.start()

    def stop(self) -> None:
        self._run = False
        if self._th is not None:
            self._th.join(timeout=1.0)
            self._th = None
        if self._old is not None:
            import termios
            fd = self.stream.fileno()
            termios.tcsetattr(fd, termios.TCSADRAIN, self._old)
            # V9.0.1: le lettere scritte DOPO il tasto di stop (es. "b" ha fermato, "asta" resta) vengono
            # buttate via, così non diventano un comando non voluto al prompt successivo
            termios.tcflush(fd, termios.TCIFLUSH)
            self._old = None


class MicStream:
    """Microfono SEMPRE acceso (un solo arecord che manda l'audio grezzo): niente pezzi separati,
    quindi una parola non può essere tagliata a metà fra due registrazioni."""

    RATE = 16000

    def __init__(self, device: str = "default", keep_s: float = 4.0):
        self.device, self.keep = device, int(keep_s * self.RATE) * 2
        self.buf = bytearray()
        self.proc, self._th, self._lock = None, None, threading.Lock()
        self.error = ""

    def start(self) -> None:
        import subprocess
        self.buf = bytearray()
        self.error = ""
        try:
            self.proc = subprocess.Popen(["arecord", "-q", "-D", self.device, "-f", "S16_LE", "-r", str(self.RATE),
                                          "-c", "1", "-t", "raw"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as exc:                                    # arecord mancante
            self.proc, self.error = None, f"{type(exc).__name__}: {exc}"
            return

        def read():
            while True:
                chunk = self.proc.stdout.read(1600)          # 0,05 s
                if not chunk:
                    err = self.proc.stderr.read().decode(errors="replace").strip()
                    self.error = err or f"arecord terminato (codice {self.proc.poll()})"
                    return
                with self._lock:
                    self.buf += chunk
                    if len(self.buf) > self.keep:
                        del self.buf[:len(self.buf) - self.keep]

        self._th = threading.Thread(target=read, daemon=True)
        self._th.start()

    def window(self, seconds: float):
        import numpy as np
        n = int(seconds * self.RATE) * 2
        with self._lock:
            data = bytes(self.buf[-n:])
        return np.frombuffer(data, dtype=np.int16)

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=1.0)
            except Exception:
                self.proc.kill()
        self.proc = None




class VoiceStop:
    """STOP a voce mentre il braccio si muove.
    Ogni hop_s secondi guarda gli ultimi window_s secondi di microfono:
      1) volume (RMS) sotto min_rms -> silenzio, Whisper non viene chiamato;
      2) Whisper veloce, lingua riconosciuta da lui, NESSUN suggerimento di parole (V9.0.3);
      3) parola di stop SICURA (qualità >= sure_logprob e rumore <= sure_noise) -> STOP subito;
         parola di stop INCERTA -> STOP solo se si sente di nuovo in una finestra successiva entro confirm_s.
    verbose=True stampa cosa sente (testo, lingua, qualità)."""

    def __init__(self, stt, cfg_voice: dict, workdir=None, window_s: float = 1.5, hop_s: float = 0.3,
                 stream=None, verbose: bool = False, log=print):
        self.stt = stt
        self.v = cfg_voice or {}
        self.window_s, self.hop_s = window_s, hop_s
        self.min_rms = float(self.v.get("stop_min_rms", 400))
        self.lang = self.v.get("stop_lang")                 # None = la sceglie Whisper (V9.0.3)
        self.sure_logprob = float(self.v.get("stop_sure_logprob", -0.6))
        self.sure_noise = float(self.v.get("stop_sure_noise", 0.4))
        self.max_noise = float(self.v.get("stop_max_noise", 0.6))
        self.confirm_s = float(self.v.get("stop_confirm_s", 2.5))
        self._pending_hit = None                            # tempo della prima parola di stop incerta
        self.stream = stream or MicStream(self.v.get("mic_device", "default"))
        self.verbose, self.log = verbose, log
        self._run, self._th = False, None
        self.heard: list[str] = []
        self.rms_seen: list[float] = []
        self.clip_seen: list[float] = []
        self.times: list[float] = []          # V9.0.4: secondi per ogni ascolto di Whisper
        self._clip_warned = 0.0

    def check_text(self, text: str, monitor: StopMonitor) -> bool:
        self.heard.append(text)
        if text and is_stop(text):
            monitor.trigger("voce", text.strip())
            return True
        return False

    def step(self, monitor: StopMonitor) -> bool:
        """Un controllo. True = STOP dato."""
        import numpy as np
        w = self.stream.window(self.window_s)
        if len(w) < MicStream.RATE * 0.4:
            return False
        x = w.astype(np.float32)
        rms = float(np.sqrt(np.mean(x * x)))
        self.rms_seen.append(rms)
        if rms < self.min_rms:
            return False
        clip = float(np.mean(np.abs(w.astype(np.int32)) >= 32000))     # V9.0.4: quota di campioni al massimo
        self.clip_seen.append(clip)
        if clip > 0.01 and self.verbose and time.time() - self._clip_warned > 5.0:
            self._clip_warned = time.time()
            self.log(f"[stop-voce] ATTENZIONE: microfono SATURATO ({clip * 100:.0f}% campioni al massimo):"
                     " abbassa il volume d'ingresso, la voce arriva distorta")
        t0 = time.time()
        try:
            r = self.stt.quick(x / 32768.0, self.lang, None)
        except Exception as exc:
            self.heard.append(f"[errore {type(exc).__name__}: {exc}]")
            if self.verbose:
                self.log(f"[stop-voce] errore Whisper: {exc}")
            return False
        dt = time.time() - t0
        self.times.append(dt)
        allowed = self.v.get("languages")
        if self.lang is None and allowed and r.get("lang") not in allowed:
            # V9.0.5: lingua strana (es. "Баста!" [ru], "バスター" [ja]): stesso audio riascoltato in italiano
            first = r
            try:
                r = self.stt.quick(x / 32768.0, self.v.get("preferred_lang") or allowed[0], None)
                r["lang"] = f"{r.get('lang')}<-{first.get('lang')}"
            except Exception:
                r = first
            dt = time.time() - t0
            self.times[-1] = dt
        text, ns, lp = r["text"], r["no_speech_prob"], r["avg_logprob"]
        hit = bool(text) and is_stop(text)
        self.heard.append(text)
        if self.verbose and text:
            self.log(f"[stop-voce] volume {rms:5.0f} -> '{text}' [{r.get('lang')}] qualità {lp:.2f},"
                     f" rumore {ns:.2f}, {dt:.1f} s{'  <- parola di stop' if hit else ''}")
        if not hit or ns > self.max_noise:
            return False
        now = time.time()
        sure = lp >= self.sure_logprob and ns <= self.sure_noise
        if sure or (self._pending_hit is not None and now - self._pending_hit <= self.confirm_s):
            monitor.trigger("voce", text.strip())
            return True
        self._pending_hit = now                              # incerta: aspetta la conferma
        if self.verbose:
            self.log("[stop-voce] parola di stop incerta: la aspetto una seconda volta")
        return False

    def start(self, monitor: StopMonitor) -> None:
        self._run = True
        self._pending_hit = None
        self.stream.start()

        def loop():
            warned = False
            while self._run:
                time.sleep(self.hop_s)
                if getattr(self.stream, "error", "") and not warned:
                    warned = True
                    self.log(f"[stop-voce] MICROFONO NON FUNZIONA: {self.stream.error} — usa la tastiera!")
                if self.step(monitor):
                    return

        self._th = threading.Thread(target=loop, daemon=True)
        self._th.start()

    def stop(self) -> None:
        self._run = False
        if self._th is not None:
            self._th.join(timeout=5.0)
            self._th = None
        self.stream.stop()


class ConditionStop:
    """Per i test: chiama STOP quando condition() diventa vera (controllata ogni 'every' secondi)."""

    def __init__(self, condition, name: str = "test", every: float = 0.001):
        self.condition, self.name, self.every = condition, name, every
        self._run, self._th = False, None

    def start(self, monitor: StopMonitor) -> None:
        self._run = True

        def loop():
            while self._run:
                if self.condition():
                    monitor.trigger(self.name)
                    return
                time.sleep(self.every)

        self._th = threading.Thread(target=loop, daemon=True)
        self._th.start()

    def stop(self) -> None:
        self._run = False
        if self._th is not None:
            self._th.join(timeout=1.0)
            self._th = None
