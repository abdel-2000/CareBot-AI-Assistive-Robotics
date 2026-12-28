"""Disegno del gemello come la finestra UGREEN v3.4 (V11.4) — SOLO dati, niente MuJoCo qui.

Prende gli STESSI dati della camera e la STESSA trasformazione tavolo->base (TableToBase) e la STESSA mappa
(zona_raggiungibile.json, quella che disegna anche posizione_bicchiere_v3_4) e prepara, nel sistema della
BASE del robot (metri), tutto quello da disegnare nel gemello:
  - celle della zona (verde = Reachable, rosso = Out of reach), contorni, griglia gialla ogni 5 cm, bordo;
  - etichette dei bicchieri (ID, liquido, livello, X/Y, Reachable/Out of reach) con i colori della camera;
  - legenda in inglese;
  - posa della camera virtuale "UGREEN view" (APPROSSIMATA: la posa della camera vera non è misurata).
Il backend MuJoCo trasforma base -> mondo e disegna come geometrie di sola visualizzazione.
"""
from __future__ import annotations

import json
import os

# stessi colori della camera v3.4 (grafica.py, là in BGR), qui in RGB 0..1
def _rgb(bgr, a=1.0):
    return [bgr[2] / 255, bgr[1] / 255, bgr[0] / 255, a]


GREEN, RED, YELLOW = _rgb((60, 200, 90)), _rgb((60, 60, 230)), _rgb((0, 215, 255))
CUP = {"liquido_trasparente": ("Clear liquid (water?)", _rgb((255, 200, 60))),
       "liquido_scuro": ("Dark liquid (coffee/cola/tea?)", _rgb((40, 150, 255))),
       "vuoto": ("Empty", _rgb((220, 220, 220))),
       "incerto": ("Uncertain", _rgb((90, 90, 255))),
       "altro_liquido": ("Colored liquid", _rgb((200, 160, 255)))}
ZONE_ALPHA = 0.28            # come la camera v3.4


def load_zone(path: str) -> dict | None:
    if not path or not os.path.exists(path):
        return None
    with open(path) as f:
        z = json.load(f)
    z["_set"] = {(round(c[0], 1), round(c[1], 1)): bool(c[2]) for c in z["celle"]}
    return z


def in_zone(z: dict | None, X: float, Y: float):
    """Stessa regola della camera (cella più vicina)."""
    if not z:
        return None
    p = float(z["passo_cm"])
    return z["_set"].get((round(round(X / p) * p, 1), round(round(Y / p) * p, 1)))


def build(t2b, misure_cm, zone: dict | None, cups: list[dict]) -> dict:
    """misure_cm = [W, D] dalla calibrazione della camera; cups = bicchieri della camera (X_cm, Y_cm, ...)."""
    W, D = float(misure_cm[0]), float(misure_cm[1])
    P = lambda X, Y, z=0.0: t2b.to_base_plane(X, Y, z)
    out = {"yaw_rad": t2b.yaw_rad(), "cells": [], "edges": [], "grid": [], "labels": [], "legend": [],
           "source": {"zona": (zone or {}).get("creato"), "trasformazione": t2b.tipo}}
    # ---- zona: celle + contorni (stessa mappa della camera) ----
    if zone:
        p = float(zone["passo_cm"])
        s = zone["_set"]
        for (X, Y), ok in s.items():
            out["cells"].append({"p": P(X, Y), "size_m": p / 100.0, "ok": ok})
            h = p / 2
            for dx, dy, a, b in ((p, 0, (X + h, Y - h), (X + h, Y + h)), (-p, 0, (X - h, Y - h), (X - h, Y + h)),
                                 (0, p, (X - h, Y + h), (X + h, Y + h)), (0, -p, (X - h, Y - h), (X + h, Y - h))):
                nb = s.get((round(X + dx, 1), round(Y + dy, 1)))
                if nb is None or nb != ok:              # bordo della propria zona
                    out["edges"].append({"a": P(*a), "b": P(*b), "ok": ok})
    # ---- griglia gialla ogni 5 cm + bordo del tavolo ----
    x = 5.0
    while x < W - 1e-6:
        out["grid"].append({"a": P(x, 0), "b": P(x, D), "w": 1})
        x += 5.0
    y = 5.0
    while y < D - 1e-6:
        out["grid"].append({"a": P(0, y), "b": P(W, y), "w": 1})
        y += 5.0
    for a, b in (((0, 0), (W, 0)), ((W, 0), (W, D)), ((W, D), (0, D)), ((0, D), (0, 0))):
        out["grid"].append({"a": P(*a), "b": P(*b), "w": 2})
    # ---- etichette dei bicchieri (stessi testi della camera, in inglese) ----
    for c in cups:
        if c.get("X_cm") is None:
            continue
        name, col = CUP.get(c.get("contenuto"), CUP["incerto"])
        reach = c.get("in_zona")
        if reach is None:
            reach = in_zone(zone, c["X_cm"], c["Y_cm"])
        r_txt = "Robot: Reachable" if reach else "Robot: Out of reach" if reach is not None else "Robot: n/a"
        r_col = GREEN if reach else RED if reach is not None else [0.7, 0.7, 0.7, 1]
        lines = [(f"#{c.get('id')}  {name}", col),
                 (f"Level {c.get('livello')}%   X {c['X_cm']:.1f}  Y {c['Y_cm']:.1f} cm", [0.9, 0.9, 0.9, 1]),
                 (r_txt, r_col)]
        out["labels"].append({"p": P(c["X_cm"], c["Y_cm"]), "lines": lines, "cup_color": col, "_y": c["Y_cm"],
                              "_x": c["X_cm"]})
    # etichette a ALTEZZE diverse (quelle più lontane dalla camera più in alto): non si sovrappongono
    for k, lab in enumerate(sorted(out["labels"], key=lambda l: (l["_y"], l["_x"]))):
        lab["h_m"] = 0.12 + 0.048 * k
    # ---- legenda (fuori dal tavolo, davanti a sinistra, come in basso a sinistra nella camera) ----
    lx, ly = -4.0, -12.0
    out["legend"] = [{"p": P(lx, ly + 6), "text": "Reachable", "color": GREEN},
                     {"p": P(lx, ly + 3), "text": "Out of reach", "color": RED},
                     {"p": P(lx, ly), "text": "Robot base: SIMULATED", "color": None}]
    # ---- camera virtuale "UGREEN view": APPROSSIMATA (davanti al lato ID0-ID1, un po' a sinistra, in alto) ----
    out["camera"] = {"pos": P(W * 0.25, -28.0, 0.26), "target": P(W * 0.5, D * 0.5, 0.0),
                     "note": "UGREEN view: approximate (real camera pose not measured)"}
    return out
