"""N cicli COMPLETI in simulazione con il bicchiere in posizioni DIVERSE della zona raggiungibile (V11.2).

Camera FINTA (stesso formato di posizione_bicchiere_v3_1), MuJoCo locale, velocità adattiva attiva.
Per ogni ciclo: piano -> Safety -> "sì" -> presa -> sorsi -> rimesso -> HOME; poi misure:
sorsi e ml (simulati, dal livello STIMATO), bicchiere rimesso (mm), velocità massima misurata della presa
(lontano / vicino alla persona) contro i limiti del Safety Controller, distanza minima dagli ostacoli,
bordo-labbro, durata. Più due prove che DEVONO essere rifiutate (fuori zona, livello troppo basso).

    python tools/cicli_multipli.py --zona zona_raggiungibile.json --n 6
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from carebot import build, load_config, make_backend, make_kinematics  # noqa: E402
from protocols.messages import Message  # noqa: E402
from vision.finto_ugreen import BASE  # noqa: E402


def make(cfg, cups):
    from vision.cups_udp import CupsUDPListener
    lst = CupsUDPListener(clock=lambda: 0.0)
    m = {"tipo_messaggio": "carebot_bicchieri", "versione": 3, "t": 0, "fotogramma": 1,
         "calibrazione": {"stato": "ok", "marker_visti": [0, 1, 2, 3], "valida_per_movimento": True,
                          "camera_spostata": False, "misure_cm": [35.0, 24.0]}, "bicchieri": cups}
    lst.feed(m)
    be = make_backend("mujoco", False, cfg)
    return build(cfg, log=False, say=lambda *a: None, cups_listener=lst, backend=be,
                 kinematics=make_kinematics(cfg)), be


def say(bus, t):
    return bus.send(Message("user", "orchestrator", "user_input", {"text": t})).payload


def cups_at(X, Y, level, others):
    c = copy.deepcopy(BASE)
    c[2].update(X_cm=X, Y_cm=Y, livello=level)
    for k, (ox, oy) in zip((0, 1), others):
        c[k].update(X_cm=ox, Y_cm=oy)
    for x in c:
        x["visto_da_s"] = 10.0
    return c


def altri(X, Y):
    """caffè e vuoto agli angoli DAVANTI (fuori dalla traiettoria del braccio), ad almeno 12 cm dall'acqua"""
    cand = [(1.0, 0.5), (17.5, 0.5), (34.0, 0.5), (34.0, 23.5), (1.0, 23.5)]
    far = [c for c in cand if ((c[0] - X) ** 2 + (c[1] - Y) ** 2) ** 0.5 >= 12]
    return far[:2]


def picchi(bus, be, cfg):
    """velocità di PICCO misurate su tutta la traiettoria eseguita, contro i limiti del Safety Controller"""
    import numpy as np
    lim = cfg["safety"]["velocity"]
    ex = [m for m in bus.history if m.intent == "execute"]
    wps = {w["name"]: w for w in ex[-1].payload["waypoints"]} if ex else {}
    over, prev = {}, None
    for row in be.traj:
        q = np.array(row[2:])
        if prev is not None and row[1] == prev[2] and row[0] > prev[0]:
            w = float(np.abs((q - prev[1]) / (row[0] - prev[0]))[:5].max())
            near = wps.get(row[1], {}).get("near_person")
            L = lim["max_joint_near_person_rad_s"] if near else lim["max_joint_rad_s"]
            if w > L + 0.01:
                over[row[1]] = round(max(w, over.get(row[1], 0)), 2)
        prev = (row[0], q, row[1])
    return over


def un_ciclo(cfg, X, Y, level, others):
    bus, be = make(cfg, cups_at(X, Y, level, others))
    t0 = time.time()
    r1 = say(bus, "voglio bere acqua")
    out = {"tavolo_cm": [X, Y], "livello_pct": level, "piano": r1.get("status")}
    if r1.get("status") != "awaiting_confirmation":
        out["motivo"] = r1.get("reason")
        return out
    ad = bus.agents["orchestrator"].last_adaptive
    out["passi_rallentati"] = len(ad["changed"])
    out["durata_piano_s"] = [ad["total_before_s"], ad["total_after_s"]]
    r2 = say(bus, "sì")
    out.update(stato=r2.get("status"), sorsi=r2.get("sips"), ml=r2.get("ml"), motivo=r2.get("reason"))
    rep = be.report
    steps = [k for k, v in rep.items() if isinstance(v, dict) and "v_max_m_s" in v]
    near = {k for k in steps if k.startswith(("near_mouth", "approach_lip", "touch_lip", "sip", "detach", "leave_lip"))}
    out["v_max_lontano_m_s"] = max((rep[k]["v_max_m_s"] for k in steps if k not in near), default=None)
    out["v_max_vicino_persona_m_s"] = max((rep[k]["v_max_m_s"] for k in steps if k in near), default=None)
    dmins = [(rep[k]["dist"]["obstacle_min_m"], k, rep[k]["dist"]["obstacle"]) for k in steps if rep[k].get("dist")]
    if dmins:
        d = min(dmins)
        out["ostacolo_min"] = {"m": d[0], "passo": d[1], "coppia": d[2]}
    rl = [rep[k]["rim_to_lip_mm"] for k in steps if k.startswith("sip") and k.endswith("_hold")]
    out["bordo_labbro_mm_ai_sorsi"] = rl
    out["picchi_giunti_oltre_limite_rad_s"] = picchi(bus, be, cfg)
    out["presa_bloccata_rad"] = {k: rep[k].get("blocked_rad") for k in ("descend_glass", "grasp_glass", "place_glass")
                                 if k in rep}
    g = rep.get("glass_back_on_table")
    out["bicchiere_rimesso_mm"] = g["offset_xy_mm"] if g else None
    out["in_home"] = bool(be.at_home())
    out["secondi_calcolo"] = round(time.time() - t0)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zona", default="zona_raggiungibile.json")
    ap.add_argument("--n", type=int, default=6)
    ap.add_argument("--livello", type=int, default=85)
    ap.add_argument("--seme", type=int, default=7)
    ap.add_argument("--out", default="logs/cicli_multipli.json")
    a = ap.parse_args()
    cfg = load_config()
    cfg["safety"]["require_confirmation"] = True
    z = json.load(open(a.zona))
    p = z["passo_cm"]
    okset = {(round(c[0], 1), round(c[1], 1)) for c in z["celle"] if c[2]}
    # solo celle INTERNE (anche le 4 vicine sono raggiungibili): i bordi della mappa (passo 2 cm) sono fragili
    interne = sorted(c for c in okset if all((round(c[0] + dx, 1), round(c[1] + dy, 1)) in okset
                                            for dx, dy in ((p, 0), (-p, 0), (0, p), (0, -p))))
    pick = [interne[int(i * (len(interne) - 1) / max(1, a.n - 1))] for i in range(a.n)]
    print(f"celle raggiungibili {len(okset)}, interne {len(interne)}; posizioni: {pick}")
    res = []
    for X, Y in pick:
        r = un_ciclo(cfg, X, Y, a.livello, altri(X, Y))
        res.append(r)
        print(json.dumps(r, ensure_ascii=False), flush=True)
    neg = [("fuori zona", 30.0, 20.0, a.livello), ("livello 58% (reale)", pick[1][0], pick[1][1], 58)]
    for name, X, Y, lv in neg:
        r = un_ciclo(cfg, X, Y, lv, altri(X, Y))
        r["prova"] = name
        res.append(r)
        print(json.dumps(r, ensure_ascii=False), flush=True)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    json.dump({"zona": a.zona, "livello_pct": a.livello, "cicli": res, "limiti_safety": cfg["safety"]["velocity"]},
              open(a.out, "w"), indent=1, ensure_ascii=False)
    fatti = sum(1 for r in res[:a.n] if r.get("stato") == "done")
    print(f"\n{fatti}/{a.n} cicli completi")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
