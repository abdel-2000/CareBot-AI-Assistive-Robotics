"""V10: angoli del modello MuJoCo/IK (radianti) <-> angoli di LeRobot (gradi; pinza 0..100).

La calibrazione di LeRobot mette lo zero dove decide lei (metà corsa), il modello MuJoCo ha il suo zero:
per ogni giunto  gradi_LeRobot = segno * gradi(rad_modello) + offset_gradi.
I valori in config ("lerobot.joint_map") sono DA MISURARE il giorno che arriva il robot
(python -m backends.leggi_so101 con il braccio in posa nota). Finché "calibrated" è false
il backend NON muove il robot.
"""
from __future__ import annotations

import math

JOINTS5 = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll"]


class JointMap:
    def __init__(self, cfg: dict | None = None):
        c = cfg or {}
        jm = c.get("joint_map", {})
        self.sign = {j: float(jm.get(j, {}).get("sign", 1.0)) for j in JOINTS5}
        self.offset = {j: float(jm.get(j, {}).get("offset_deg", 0.0)) for j in JOINTS5}
        g = c.get("gripper_map", {})
        self.g_rad = (float(g.get("closed_rad", 0.0)), float(g.get("open_rad", 1.0)))
        self.g_pct = (float(g.get("closed_pct", 0.0)), float(g.get("open_pct", 60.0)))
        self.calibrated = bool(c.get("calibrated", False))

    def to_robot(self, q6) -> dict:
        out = {j: self.sign[j] * math.degrees(q6[i]) + self.offset[j] for i, j in enumerate(JOINTS5)}
        (r0, r1), (p0, p1) = self.g_rad, self.g_pct
        out["gripper"] = p0 + (q6[5] - r0) * (p1 - p0) / (r1 - r0)
        return out

    def to_model(self, pos: dict) -> list[float]:
        q = [math.radians((pos[j] - self.offset[j]) / self.sign[j]) for j in JOINTS5]
        (r0, r1), (p0, p1) = self.g_rad, self.g_pct
        q.append(r0 + (pos["gripper"] - p0) * (r1 - r0) / (p1 - p0))
        return q
