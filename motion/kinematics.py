"""Cinematica del SO-101 per CareBot (V7).

Adattatore sopra la IK dell'utente (motion/so101_ik.py, copia invariata di so101_bere_v7):
  - converte i punti dal sistema della BASE del robot (quello degli agenti) al MONDO della scena;
  - limita la IK ai limiti dei giunti del Safety Controller (meno il margine), così la IK non
    propone mai pose che la sicurezza rifiuterebbe;
  - dopo la presa tiene il bicchiere DRITTO (vincolo "verticale", come ciclo_bere.py);
  - continuità: ogni posa parte dalla precedente (niente salti di giunto).
Serve solo MuJoCo per la cinematica (nessun rendering, nessuna simulazione).
"""
from __future__ import annotations

import os

import numpy as np

JOINTS = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll"]
# HOME di ciclo_bere.py era [1.0, -1.60, 1.55, 1.00, 0.0]: il gomito (1.55) è a 1 grado dal limite
# del SO-101 (1.5708) e il Safety Controller (margine 0.05 rad) la rifiuta -> CareBot usa 1.50.
HOME = [1.0, -1.60, 1.50, 1.00, 0.0]
GRIPPER = {"open": 1.0, "close": 0.0}         # APERTA, CHIUSA di ciclo_bere.py


class SO101Kinematics:
    def __init__(self, scene_xml: str, joint_limits: dict | None = None, margin: float = 0.05,
                 max_error_m: float = 0.003, seeds: int = 10, grasp_center=None):
        import mujoco
        from motion.so101_ik import IK
        self.mujoco = mujoco
        self.xml = os.path.expanduser(scene_xml)
        self.m = mujoco.MjModel.from_xml_path(self.xml)
        self.ik = IK(self.m)
        self.g_loc_free = self.ik.g_loc.copy()                   # G_LOC dell'utente: presa
        # V8: dove sta DAVVERO il centro del bicchiere nella pinza dopo la presa (misurato in MuJoCo 3.17)
        self.g_loc_held = np.asarray(grasp_center, float) if grasp_center is not None else self.g_loc_free.copy()
        self.max_error = max_error_m
        self.seeds = seeds
        # limiti: intersezione tra il modello e il Safety Controller (meno il margine)
        if joint_limits:
            lo = np.array([joint_limits[j][0] + margin for j in JOINTS])
            hi = np.array([joint_limits[j][1] - margin for j in JOINTS])
            self.ik.lo = np.maximum(self.ik.lo, lo)
            self.ik.hi = np.minimum(self.ik.hi, hi)
        d = mujoco.MjData(self.m)
        mujoco.mj_forward(self.m, d)
        b = mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_BODY, "base")
        self.R_wb = d.xmat[b].reshape(3, 3).copy()
        self.p_wb = d.xpos[b].copy()
        self.up = None
        self.sign = 1.0

    def to_world(self, p_base) -> np.ndarray:
        return self.R_wb @ np.asarray(p_base, float) + self.p_wb

    def to_base(self, p_world) -> np.ndarray:
        return self.R_wb.T @ (np.asarray(p_world, float) - self.p_wb)

    def solve(self, p_base, q0=None, upright: bool = False) -> tuple[np.ndarray, float, float]:
        """-> (5 giunti, errore di posizione in m, inclinazione del bicchiere in gradi)."""
        p = self.to_world(p_base)
        vert = self.up if (upright and self.up is not None) else None
        q, err, _ = self.ik.risolvi(p, q0=None if q0 is None else np.asarray(q0, float),
                                    semi=self.seeds if q0 is not None else 3 * self.seeds, verticale=vert)
        tilt = 0.0
        if vert is not None:
            R = self.ik.fk(q)[1]
            tilt = float(np.degrees(np.arccos(np.clip((R @ self.ik.asse_loc) @ vert, -1, 1))))
        return q, float(err), tilt

    def remember_grasp(self, q) -> None:
        """Alla presa: 'su' del bicchiere = asse y della pinza (verticale), da mantenere poi.
        Da qui la IK guida il centro VERO del bicchiere tenuto (g_loc_held)."""
        R = self.ik.fk(np.asarray(q, float))[1]
        a = R @ self.ik.asse_loc
        self.sign = float(np.sign(a[2] or 1.0))
        self.up = np.array([0.0, 0.0, 1.0]) * self.sign
        self.ik.g_loc = self.g_loc_held.copy()

    def release(self) -> None:
        self.ik.g_loc = self.g_loc_free.copy()
        self.up = None

    def solve_axis(self, p_base, axis_base, q0) -> tuple[np.ndarray, float, float]:
        """V8 (bevuta): centro del bicchiere in p_base e ASSE del bicchiere = axis_base (inclinato).
        Come percorso_b di ciclo_bere.py: w_vert 3, polso libero (w_rad 0, w_dita 0, w_oriz 0)."""
        p = self.to_world(p_base)
        ax = self.R_wb @ np.asarray(axis_base, float)
        ax /= np.linalg.norm(ax)
        ik = self.ik
        old = ik.w_vert, ik.w_rad, ik.w_dita
        ik.w_vert, ik.w_rad, ik.w_dita = 3.0, 0.0, 0.0
        try:
            q, err, _ = ik.risolvi(p, q0=np.asarray(q0, float), semi=self.seeds, w_oriz=0.0,
                                   verticale=self.sign * ax)
        finally:
            ik.w_vert, ik.w_rad, ik.w_dita = old
        R = ik.fk(q)[1]
        got = self.sign * (R @ ik.asse_loc)
        dev = float(np.degrees(np.arccos(np.clip(got @ ax, -1, 1))))
        return q, float(err), dev

    @staticmethod
    def as_dict(q, gripper: str) -> dict:
        out = {j: round(float(v), 4) for j, v in zip(JOINTS, q)}
        out["gripper"] = GRIPPER[gripper]
        return out
