"""Mappa della ZONA RAGGIUNGIBILE dal robot sul tavolo (V11.2) -> zona_raggiungibile.json

Per ogni cella del tavolo (sistema ArUco, cm) mette un bicchiere lì e controlla il ciclo di bevuta COMPLETO
esattamente come farebbe CareBot prima di muovere:
  1. IK del SO-101 per tutti i passi (presa, bocca, sorsi, ritorno);
  2. Safety Controller: spazio di lavoro, limiti dei giunti con margine, velocità, inclinazione (check_plan);
  3. collisioni previste con la scena MuJoCo (tavolo, persona...) con il bicchiere in quella cella.
Gli ALTRI bicchieri NON sono nella mappa (cambiano ogni volta): le collisioni con loro si controllano
al momento del piano. Anche il livello dell'acqua non c'entra (sorsi di base 25/32 gradi).
La trasformazione tavolo->robot è quella del config (oggi SIMULATA): la mappa vale solo per quella.

    ~/carebot_venv/bin/python tools/mappa_zona.py --larghezza 35 --profondita 24
    -> zona_raggiungibile.json (copialo in ~/posizione_bicchiere_v3_1/)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.motion_agent import MotionAgent  # noqa: E402
from carebot import load_config, make_backend, make_kinematics  # noqa: E402
from protocols.messages import Message  # noqa: E402
from safety.safety_controller import SafetyController  # noqa: E402
from vision.table_to_base import TableToBase  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--larghezza", type=float, required=True, help="cm fra ID0 e ID1 (come in posizione_bicchiere)")
    ap.add_argument("--profondita", type=float, required=True, help="cm fra ID0 e ID2")
    ap.add_argument("--passo", type=float, default=2.0)
    ap.add_argument("--out", default="zona_raggiungibile.json")
    ap.add_argument("--senza-collisioni", action="store_true", help="più veloce: solo IK + Safety")
    ap.add_argument("--dinamica", action="store_true",
                    help="in più: esegue DAVVERO avvicinamento, discesa, presa e sollevamento in MuJoCo")
    a = ap.parse_args()

    cfg = load_config()
    t2b = TableToBase(cfg["ugreen"]["tavolo_to_base"])
    kin = make_kinematics(cfg)
    motion = MotionAgent(cfg["robot"], kinematics=kin, say=lambda *x: None)
    safety = SafetyController(cfg["safety"])
    be = None if a.senza_collisioni else make_backend("mujoco", False, cfg)
    if be is not None:
        be.log_distances = False
    mouth = cfg["scene"]["person"]["mouth_position_m"]
    celle, motivi = [], {}
    t0 = time.time()
    nx, ny = int(a.larghezza // a.passo) + 1, int(a.profondita // a.passo) + 1
    for iy in range(ny):
        for ix in range(nx):
            X, Y = round(ix * a.passo, 1), round(iy * a.passo, 1)
            g = t2b.to_base(X, Y)
            r = motion.on_plan_drink(Message("mappa", "motion", "plan_drink", {"glass_m": g, "mouth_m": mouth}))
            ok, why = r.ok, r.error
            if ok:
                ok, why, _ = safety.check_plan(r.payload["waypoints"])
            if ok and be is not None:
                pr = be.place_cups(g, [])
                if not pr.get("ok"):
                    ok, why = False, pr.get("error", "glass not on the table")
                else:
                    hits = be.check_collisions(r.payload["waypoints"])
                    ok, why = (not hits), (hits[0] if hits else "")
                if ok and a.dinamica:                       # la fisica vera della presa
                    for wp in r.payload["waypoints"][:4]:   # approach, descend, grasp, lift
                        rr = be.run_step(wp)
                        if not rr.get("ok"):
                            ok, why = False, "dinamica: " + rr.get("error", "?")
                            break
                be.reset_home()
            celle.append([X, Y, bool(ok)])
            if not ok:
                import re
                w = why or "?"
                if w.startswith("IK cannot reach"):
                    k = "IK: precisione > 3 mm a " + w.split()[3]
                elif "out of reach" in w:
                    k = "fuori portata (> 45 cm)"
                elif "outside limits" in w:
                    k = "limite giunto (" + re.findall(r"joint (\w+)", w)[0] + ") a " + w.split(":")[0]
                elif "collision" in w:
                    k = "collisione con la scena"
                elif w.startswith("dinamica"):
                    k = "dinamica: " + re.sub(r"[-\d.]+", "N", w.split(": ", 1)[1])[:45]
                else:
                    k = re.sub(r"[-\d.]+", "N", w)[:50]
                motivi[k] = motivi.get(k, 0) + 1
        print(f"Y={Y:5.1f} " + "".join("#" if c[2] else "." for c in celle[-nx:]), flush=True)
    out = {"tipo": t2b.tipo, "passo_cm": a.passo, "misure_cm": [a.larghezza, a.profondita],
           "trasformazione": t2b.meta(), "controlli": ["IK", "limiti giunti + margine", "Safety check_plan"]
           + ([] if a.senza_collisioni else ["collisioni con la scena MuJoCo (senza altri bicchieri)"])
           + (["fisica: avvicinamento + discesa + presa + sollevamento eseguiti in MuJoCo"] if a.dinamica else []),
           "scena": cfg["motion"]["scene_xml"], "creato": time.strftime("%Y-%m-%d %H:%M"),
           "celle": celle, "motivi_rifiuto": motivi}
    with open(a.out, "w") as f:
        json.dump(out, f, indent=1)
    n = sum(c[2] for c in celle)
    print(f"\n{n}/{len(celle)} celle raggiungibili ({time.time() - t0:.0f} s) -> {a.out}")
    print("motivi di rifiuto:", motivi)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
