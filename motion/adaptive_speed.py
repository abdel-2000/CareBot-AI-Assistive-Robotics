"""Adaptive Speed Control (V11.2).

Regola: la velocità si adatta alle DISTANZE, ma può solo DIMINUIRE.
  - la durata di un passo può solo aumentare (mai più veloce del piano originale);
  - i waypoint (la traiettoria geometrica) NON cambiano: cambia solo il tempo;
  - dopo l'adattamento il Safety Controller ricontrolla TUTTO il piano (velocità, giunti, spazio,
    collisioni) e firma il gettone sul piano adattato. Nessun limite di sicurezza viene toccato.

Distanze usate (per il punto di ARRIVO di ogni passo):
  - bicchiere: centro della presa -> bicchiere da prendere / da rimettere (fasi vicino al tavolo);
  - bocca:     bicchiere -> labbro (fasi vicino alla persona);
  - ostacoli:  minima distanza robot <-> ostacoli simulati (tavolo, persona, altri bicchieri), dal gemello
               MuJoCo con i giunti pianificati. Con il dry-run non c'è: dichiarata "non disponibile".
fattore = 1 lontano (>= far), min_factor vicino (<= near), lineare in mezzo; si usa il più piccolo.
Bicchiere e bocca contano SOLO quando il passo si AVVICINA (la distanza all'arrivo è minore di quella alla
partenza): rallentare mentre ci si allontana non rende niente più sicuro e, con una presa ad attrito, dà
al bicchiere più tempo per scivolare (trovato nei 6 cicli del 25/12: lift_glass rallentato -> bicchiere a
40 mm dalla presa, limite 40 mm). Gli ostacoli contano sempre. La presa (grasp/release) è "controllata".
I passi di CONTATTO col labbro e le attese dei sorsi non vengono toccati: sono già alla velocità minima
(contact_speed) e allungare l'attesa del sorso non renderebbe nulla più sicuro.
"""
from __future__ import annotations

import math

DEFAULT = {
    "enabled": True,
    "glass": {"far_m": 0.12, "near_m": 0.03, "min_factor": 0.5},
    "mouth": {"far_m": 0.20, "near_m": 0.06, "min_factor": 0.6},
    "obstacles": {"far_m": 0.05, "near_m": 0.01, "min_factor": 0.5},
}

GLASS_STEPS = {"approach_glass", "descend_glass", "grasp_glass", "lift_glass",
               "above_place", "place_glass", "release_glass", "clear_glass"}


def ramp(d, c: dict) -> float:
    if d is None:
        return 1.0
    if d >= c["far_m"]:
        return 1.0
    if d <= c["near_m"]:
        return c["min_factor"]
    k = (d - c["near_m"]) / (c["far_m"] - c["near_m"])
    return c["min_factor"] + (1.0 - c["min_factor"]) * k


def adapt(waypoints: list[dict], glass_xyz, mouth_xyz, obstacle_dists: list[dict] | None = None,
          cfg: dict | None = None) -> dict:
    c = {**DEFAULT, **(cfg or {})}
    if not c.get("enabled", True):
        return {"enabled": False}
    obst = {o["name"]: o.get("obstacle_min_m") for o in (obstacle_dists or [])}
    changed, total0, total1 = [], 0.0, 0.0
    prev = None
    for wp in waypoints:
        p_prev, prev = prev, (wp if wp.get("xyz") is not None else prev)
        t0 = float(wp.get("duration_s") or 0.0)
        total0 += t0
        if wp.get("xyz") is None or wp.get("contact") or wp.get("hold_s"):
            total1 += t0
            continue
        def closing(target):
            """distanza all'arrivo, solo se il passo si avvicina al bersaglio (o resta lì: presa/rilascio)"""
            d1 = math.dist(wp["xyz"], target)
            if p_prev is None:
                return d1
            d0 = math.dist(p_prev["xyz"], target)
            return d1 if d1 <= d0 + 1e-4 else None
        dg = closing(glass_xyz) if wp["name"] in GLASS_STEPS else None
        dm = closing(mouth_xyz) if mouth_xyz is not None and wp["name"] not in GLASS_STEPS else None
        do = obst.get(wp["name"]) if obstacle_dists is not None else None
        f = {"glass": ramp(dg, c["glass"]), "mouth": ramp(dm, c["mouth"]), "obstacles": ramp(do, c["obstacles"])}
        why = min(f, key=f.get)
        fac = f[why]
        wp["dist_plan"] = {"glass_m": None if dg is None else round(dg, 4), "mouth_m": None if dm is None else round(dm, 4),
                           "obstacle_m": do, "source": "piano (simulato/stimato)"}
        if fac < 1.0:
            t1 = round(t0 / fac + 0.005, 2)
            if t1 > t0:
                wp["duration_s"] = t1
                wp["speed_factor"] = round(fac, 2)
                wp["speed_reason"] = why
                changed.append({"name": wp["name"], "factor": round(fac, 2), "reason": why,
                                "from_s": t0, "to_s": t1})
        total1 += float(wp["duration_s"])
    return {"enabled": True, "changed": changed, "total_before_s": round(total0, 1), "total_after_s": round(total1, 1),
            "obstacles": "simulate (gemello MuJoCo)" if obstacle_dists is not None else "non disponibili (dry-run)"}
