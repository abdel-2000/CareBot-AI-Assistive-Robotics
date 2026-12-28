"""Acqua nel bicchiere (V8.1): quanto si beve DAVVERO a ogni sorso.

Modello semplice e onesto, uguale per dry-run e MuJoCo:
- l'acqua ha la superficie ORIZZONTALE; quando il bicchiere si inclina di theta, il volume non cambia
  e la superficie passa sempre per lo stesso punto dell'asse (livello 'level', misurato lungo l'asse
  dal fondo esterno del bicchiere);
- dal lato del labbro la superficie arriva a  level + R * tan(theta);
- si beve SOLO se questa altezza supera il bordo ('rim'): esce l'acqua che sta sopra il bordo,
  al massimo max_sip_ml per sorso. Altrimenti 0 ml: il robot ha fatto il gesto, ma l'acqua non è arrivata.
Valido finché la superficie non scopre il fondo (level - R*tan(theta) > bottom): sempre vero con i
livelli e gli angoli di questa versione (controllato in tests/test_v81_acqua.py).
"""
from __future__ import annotations

import math

DEFAULT = {"fill_level_m": 0.080, "rim_m": 0.090, "bottom_m": 0.0042, "radius_m": 0.0276, "max_sip_ml": 15.0}


class GlassWater:
    def __init__(self, fill_level_m=None, rim_m=None, bottom_m=None, radius_m=None, max_sip_ml=None):
        d = DEFAULT
        self.level = fill_level_m if fill_level_m is not None else d["fill_level_m"]
        self.rim = rim_m if rim_m is not None else d["rim_m"]
        self.bottom = bottom_m if bottom_m is not None else d["bottom_m"]
        self.R = radius_m if radius_m is not None else d["radius_m"]
        self.max_sip_ml = max_sip_ml if max_sip_ml is not None else d["max_sip_ml"]
        self.start_level = self.level
        self.sips: list[dict] = []

    @classmethod
    def from_config(cls, cfg: dict | None):
        w = ((cfg or {}).get("robot", {}).get("drink", {}) or {}).get("water", {})
        return cls(w.get("fill_level_m"), w.get("rim_m"), w.get("bottom_m"), w.get("radius_m"), w.get("max_sip_ml"))

    def set_fraction(self, frac: float, source: str = "stimato_spill") -> float:
        """V11.2: livello dal riempimento misurato dalla camera (0..1 dell'altezza del bicchiere).
        Da chiamare SOLO prima di un ciclo (braccio in HOME, pinza vuota). Dato STIMATO, non misurato in mm."""
        frac = min(1.0, max(0.0, float(frac)))
        self.level = min(self.rim, max(self.bottom, frac * self.rim))
        self.start_level = self.level
        self.sips = []
        self.level_source = source
        return self.level

    def tilt_needed_deg(self, level: float | None = None) -> float:
        """Inclinazione a cui l'acqua arriva al bordo (stesso modello di min_tilt_deg)."""
        lv = self.level if level is None else level
        return math.degrees(math.atan(max(0.0, self.rim - lv) / self.R))

    @property
    def area_m2(self) -> float:
        return math.pi * self.R ** 2

    def ml(self, dh_m: float) -> float:
        return dh_m * self.area_m2 * 1e6

    def lip_side_height(self, tilt_deg: float) -> float:
        return self.level + self.R * math.tan(math.radians(tilt_deg))

    def min_tilt_deg(self) -> float:
        """Inclinazione minima perché l'acqua arrivi al bordo con il livello attuale."""
        return math.degrees(math.atan(max(0.0, self.rim - self.level) / self.R))

    def level_after_sip(self, tilt_deg: float) -> float:
        over = self.lip_side_height(tilt_deg) - self.rim
        if over <= 0:
            return self.level
        dh = min(over, self.max_sip_ml / (self.area_m2 * 1e6))
        return max(self.bottom, self.level - dh)

    def drink(self, tilt_deg: float, sip: int | None = None) -> float:
        """Esegue il sorso (cambia il livello) e restituisce i ml bevuti (0 = non arrivata al labbro)."""
        new = self.level_after_sip(tilt_deg)
        got = self.ml(self.level - new)
        self.sips.append({"sip": sip, "tilt_deg": round(tilt_deg, 1), "ml": round(got, 1),
                          "reached_lip": got > 0.05, "min_tilt_deg": round(self.min_tilt_deg(), 1)})
        self.level = new
        return got

    def new_task(self) -> None:
        """V9.1: conteggio dei sorsi da zero per ogni compito (il livello dell'acqua resta quello vero)."""
        self.sips = []
        self.start_level = self.level

    def summary(self) -> dict:
        ok = [s for s in self.sips if s["reached_lip"]]
        return {"sips_done": len(self.sips), "sips_reached_lip": len(ok),
                "ml": round(sum(s["ml"] for s in self.sips), 1),
                "level_start_mm": round(self.start_level * 1000, 1), "level_end_mm": round(self.level * 1000, 1),
                "sips": self.sips}
