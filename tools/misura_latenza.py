"""MISURA della latenza della camera e della stabilità degli ID (V11.2). Non muove niente.

Terminale 1:  cd ~/posizione_bicchiere_v3_1 && ./avvia.sh --udp 127.0.0.1:5006
Terminale 2:  ~/carebot_venv/bin/python tools/misura_latenza.py --secondi 60
(bicchieri FERMI sul tavolo, marker visibili)

Misura (dati REALI, stesso orologio del PC):
  - intervallo fra due messaggi (quanti fotogrammi al secondo arrivano davvero);
  - tempo di elaborazione di ogni foto (YOLO + SPILL + ArUco);
  - età della foto all'arrivo;
  - quanti ID NUOVI compaiono con i bicchieri fermi (stabilità degli ID).
Poi PROPONE le soglie (non le scrive da solo) e calcola la conseguenza per la sicurezza: quanti cm può
percorrere il braccio prima che la camera possa fermarlo, alle velocità del piano.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from carebot import load_config  # noqa: E402
from vision.cups_udp import CupsUDPListener  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--secondi", type=float, default=60)
    ap.add_argument("--out", default="logs/latenza_camera.json")
    a = ap.parse_args()
    cfg = load_config()
    u = cfg.get("ugreen", {})
    lst = CupsUDPListener(u.get("udp_host", "127.0.0.1"), u.get("udp_port", 5006), forget_s=3600).start()
    print(f"misuro per {a.secondi:.0f} s ... (bicchieri fermi, marker visibili)")
    ids_seen, cups_per_frame, cal_bad = set(), [], 0
    last_seen, gaps = {}, {}          # V11.2.1: per ogni ID, i "buchi" (secondi senza vederlo) mentre è fermo
    t0 = time.time()
    last_frame = None
    while time.time() - t0 < a.secondi:
        time.sleep(0.05)
        with lst._lock:
            msg = lst.latest
        if msg is None or msg.get("fotogramma") == last_frame:
            continue
        last_frame = msg.get("fotogramma")
        ids_seen |= {c["id"] for c in msg.get("bicchieri", [])}
        now = time.time()
        for c in msg.get("bicchieri", []):
            if c["id"] in last_seen:
                gaps.setdefault(c["id"], []).append(now - last_seen[c["id"]])
            last_seen[c["id"]] = now
        cups_per_frame.append(len(msg.get("bicchieri", [])))
        if not (msg.get("calibrazione") or {}).get("valida_per_movimento"):
            cal_bad += 1
    lst.stop()
    st = lst.latency_stats()
    if not st.get("intervallo_s"):
        print("Nessun dato: posizione_bicchiere è avviato con --udp 127.0.0.1:5006 ?")
        return 1
    n_frames = len(cups_per_frame)
    typical = max(set(cups_per_frame), key=cups_per_frame.count) if cups_per_frame else 0
    print("\n=== MISURE (secondi) ===")
    for k, v in st.items():
        print(f"  {k:<15} mediana {v['p50']:.3f}  p95 {v['p95']:.3f}  p99 {v['p99']:.3f}  max {v['max']:.3f}  (n={v['n']})")
    fps = 1.0 / st["intervallo_s"]["p50"]
    print(f"  fotogrammi al secondo (mediana): {fps:.2f}")
    print(f"  bicchieri per fotogramma (tipico): {typical}; ID diversi visti: {len(ids_seen)} "
          f"-> ID nuovi in più: {max(0, len(ids_seen) - typical)} in {a.secondi:.0f} s")
    print(f"  fotogrammi con calibrazione NON valida: {cal_bad}/{n_frames}")

    import numpy as np
    allg = [g for v in gaps.values() for g in v]
    gap_max = max(allg) if allg else None
    if allg:
        print("\n=== BUCHI DI RILEVAMENTO (bicchiere fermo ma non visto) ===")
        for i, v in sorted(gaps.items()):
            arr = np.array(v)
            print(f"  #{i}: buco massimo {arr.max():.2f} s, p99 {np.percentile(arr, 99):.2f} s, "
                  f"buchi > 0,3 s: {int((arr > 0.3).sum())}")
    iv, ag = st["intervallo_s"], st.get("eta_arrivo_s")
    sug_msg = round(iv["p99"] + 0.3, 1)
    sug_foto = round((ag["p99"] if ag else 0) + iv["p99"] + 0.2, 1) if ag else None
    print("\n=== SOGLIE PROPOSTE (da confermare, NON scritte nel config) ===")
    print(f"  max_eta_messaggio_s ~ {sug_msg}  (p99 intervallo + 0,3 s; oggi {u['selector']['max_eta_messaggio_s']})")
    if sug_foto:
        print(f"  max_eta_foto_s      ~ {sug_foto}  (p99 età all'arrivo + p99 intervallo + 0,2 s)")
    else:
        print("  max_eta_foto_s: la camera non manda t_cattura (serve posizione_bicchiere_v3_1)")
    sug_cup = round(max(0.5, (gap_max or 0) * 2 + 0.2), 1) if gap_max is not None else None
    if sug_cup:
        print(f"  max_eta_bicchiere_s ~ {sug_cup}  (2 x buco massimo misurato {gap_max:.2f} s + 0,2 s; oggi 1.5)")
    worst = (sug_foto or sug_msg) + 0.1 + 0.05      # + controllo VisionWatch ogni 0,1 s + arresto backend
    print(f"\n=== CONSEGUENZA PER LA SICUREZZA (reazione della camera ~{worst:.1f} s) ===")
    if sug_cup:
        wc = sug_cup + 0.1 + 0.05
        print(f"  bicchiere TOLTO: STOP dopo ~{wc:.1f} s -> a 0,05 m/s {0.05 * wc * 100:.1f} cm, a 0,10 m/s {0.10 * wc * 100:.1f} cm")
    for v, label in ((0.15, "massimo Safety (lontano)"), (0.10, "normale del piano"),
                     (0.05, "vicino al bicchiere (velocità adattiva)"), (0.03, "vicino alla persona")):
        print(f"  a {v:.2f} m/s ({label}): il braccio percorre fino a {v * worst * 100:.1f} cm prima dello STOP della camera")
    print("  Lo STOP da tastiera/voce NON dipende dalla camera.")
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w") as f:
        json.dump({"misure_s": st, "fps": round(fps, 2), "id_nuovi": max(0, len(ids_seen) - typical),
                   "calibrazione_non_valida": [cal_bad, n_frames], "proposta": {"max_eta_messaggio_s": sug_msg,
                   "max_eta_foto_s": sug_foto, "max_eta_bicchiere_s": sug_cup},
                   "buco_max_s": None if gap_max is None else round(gap_max, 3), "reazione_s": round(worst, 2), "data": time.strftime("%Y-%m-%d %H:%M")},
                  f, indent=1)
    print(f"\nsalvato: {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
