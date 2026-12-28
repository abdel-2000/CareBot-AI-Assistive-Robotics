"""Trasformazione TAVOLO (camera UGREEN + ArUco) -> BASE del robot (V11.1).

Sistema del tavolo: origine = centro del marker ID0, X verso ID1, Y verso ID2, in cm, Z in su.
Sistema della base: quello di CareBot/IK (metri).

ATTENZIONE: per ora la trasformazione è "SIMULATA". Dove sta la base del robot rispetto al
marker ID0 l'abbiamo DECISO noi per la scena MuJoCo, non l'abbiamo misurato. Con il robot fisico serve
una calibrazione vera (tipo "fisica_calibrata"); il Safety Controller rifiuta una trasformazione
"simulata" con un backend fisico (R17).

Z: la camera NON misura Z. Il fondo del bicchiere sta sul piano del tavolo (quello dei marker, z = 0
nella base, come nella scena) e il centro è a metà dell'altezza del bicchiere, che è un PARAMETRO
configurato (bicchiere della simulazione), non una misura. Lo diciamo esplicitamente in 'z_fonte'.
Scala 1:1 (nessun ingrandimento): i cm del tavolo restano cm veri.
"""
from __future__ import annotations

import math


class TableToBase:
    def __init__(self, cfg: dict):
        self.tipo = cfg.get("tipo", "simulata")
        self.base_cm = [float(v) for v in cfg["base_in_tavolo_cm"]]   # dove sta la base nel sistema del tavolo
        self.rot = math.radians(float(cfg.get("rotazione_z_deg", 0.0)))  # angolo fra X tavolo e x base
        self.z_tavolo = float(cfg.get("z_tavolo_m", 0.0))
        self.h_bicchiere = float(cfg.get("altezza_bicchiere_m", 0.09))
        self.nota = cfg.get("_nota", "")

    def to_base(self, X_cm: float, Y_cm: float) -> list[float]:
        dx = (X_cm - self.base_cm[0]) / 100.0
        dy = (Y_cm - self.base_cm[1]) / 100.0
        c, s = math.cos(self.rot), math.sin(self.rot)
        return [round(c * dx - s * dy, 4), round(s * dx + c * dy, 4), round(self.z_tavolo + self.h_bicchiere / 2, 4)]

    def to_base_plane(self, X_cm: float, Y_cm: float, z_m: float = 0.0) -> list[float]:
        """V11.2: punto SUL piano del tavolo (per disegnare marker e bordo nel gemello)."""
        x, y, _ = self.to_base(X_cm, Y_cm)
        return [x, y, round(self.z_tavolo + z_m, 4)]

    def yaw_rad(self) -> float:
        return self.rot

    def to_table(self, p_base) -> list[float]:
        c, s = math.cos(self.rot), math.sin(self.rot)
        x, y = p_base[0], p_base[1]
        dx, dy = c * x + s * y, -s * x + c * y
        return [round(dx * 100 + self.base_cm[0], 1), round(dy * 100 + self.base_cm[1], 1)]

    def meta(self) -> dict:
        return {"tipo": self.tipo, "base_in_tavolo_cm": self.base_cm, "rotazione_z_deg": round(math.degrees(self.rot), 2),
                "z_fonte": f"piano del tavolo (ArUco) + metà altezza bicchiere configurata "
                           f"({self.h_bicchiere * 100:.0f} cm): NON misurata dalla camera",
                "z_misurata": False}
