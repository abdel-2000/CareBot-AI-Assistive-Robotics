"""Prova dello STOP a voce SENZA robot (V9.0.2).

    cd ~/SO101_CareBot
    ~/carebot_venv/bin/python -m safety.prova_stop_voce --secondi 20

Stampa ogni secondo il volume del microfono e, quando parli, cosa capisce Whisper.
1) Parla normalmente (arabo, italiano, francese) 10 secondi senza dire stop: NON deve comparire "STOP SENTITO".
2) Poi di' "basta" (o "stop", "توقف", "arrête"): deve comparire.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from carebot import load_config  # noqa: E402
from safety.stop_monitor import VoiceStop  # noqa: E402


class PrintMonitor:
    def __init__(self):
        self.count = 0

    def trigger(self, source, detail=""):
        self.count += 1
        print(f"\n🛑 STOP SENTITO ({source}: '{detail}')\n", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--secondi", type=float, default=20)
    a = ap.parse_args()
    cfg = load_config()
    v = cfg["voice"]
    from voice.stt import WhisperSTT, resolve_model
    name = resolve_model(v.get("stop_stt_model", v["stt_model"]), Path(__file__).resolve().parents[1])
    print(f"[prova] carico Whisper '{name}' per lo stop ...", flush=True)
    stt = WhisperSTT(name, v.get("stt_device", "cpu"), v.get("stt_compute_type", "int8"))
    vs = VoiceStop(stt, v, verbose=True)
    mon = PrintMonitor()
    vs.stream.start()
    print(f"[prova] microfono '{v.get('mic_device', 'default')}', soglia volume {vs.min_rms:.0f}."
          f" Parla adesso ({a.secondi:.0f} s)...\n", flush=True)
    t0, last = time.time(), 0.0
    try:
        while time.time() - t0 < a.secondi:
            time.sleep(vs.hop_s)
            if vs.stream.error:
                print(f"[prova] ERRORE MICROFONO: {vs.stream.error}")
                return 1
            vs.step(mon)
            if time.time() - last >= 1.0 and vs.rms_seen:
                last = time.time()
                r = vs.rms_seen[-1]
                print(f"[prova] volume {r:5.0f} {'#' * min(40, int(r / 100))}"
                      f"{'  (sotto soglia: silenzio)' if r < vs.min_rms else ''}", flush=True)
    finally:
        vs.stream.stop()
    rms = sorted(vs.rms_seen)
    if rms:
        print(f"\n[prova] volume: minimo {rms[0]:.0f}, medio {rms[len(rms) // 2]:.0f}, massimo {rms[-1]:.0f}")
    if vs.times:
        t = sorted(vs.times)
        print(f"[prova] Whisper: {len(t)} ascolti, tempo medio {sum(t) / len(t):.2f} s, massimo {t[-1]:.2f} s")
    if vs.clip_seen:
        print(f"[prova] saturazione: {max(vs.clip_seen) * 100:.0f}% (deve essere 0%)")
    print(f"[prova] stop sentiti: {mon.count}")
    print(f"[prova] testi: {[h for h in vs.heard if h][-10:]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
