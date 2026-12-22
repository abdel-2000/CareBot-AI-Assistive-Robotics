# so101_ik.py — COPIA INVARIATA di ~/so101_bere_v7/src/so101_ik.py (IK dell utente, 6 dic 2026).
# CareBot la usa tramite motion/kinematics.py; non modificare qui: aggiornare la copia se cambia l originale.
# so101_ik.py (v7: asse_loc = asse dell'oggetto nel frame della pinza, default y; v5: w_dita = peso di 'dita alla stessa altezza'; 0 nella bevuta: lascia libero il polso) - cinematica inversa del SO-101 per la presa laterale (pinza orizzontale, dita a destra e a sinistra)
import mujoco, numpy as np
from scipy.optimize import least_squares
G_LOC = np.array([0.027, 0.0, -0.078])     # centro del bicchiere nel frame della pinza: 3 mm dal dito fisso, a meta' delle dita
class IK:
    def __init__(self, m):
        self.m = m; self.d = mujoco.MjData(m); self.gb = mujoco.mj_name2id(m, 1, 'gripper')
        mujoco.mj_forward(m, self.d); self.base = self.d.xpos[mujoco.mj_name2id(m, 1, 'base')].copy(); self.w_vert = 1.0; self.w_rad = 0.3; self.w_dita = 1.0; self.g_loc = G_LOC.copy(); self.asse_loc = np.array([0.0, 1.0, 0.0])
        self._q0 = None; self.lo = m.jnt_range[:5, 0].copy(); self.hi = m.jnt_range[:5, 1].copy()
    def fk(self, q):
        d = self.d; d.qpos[:5] = q; mujoco.mj_kinematics(self.m, d)
        R = d.xmat[self.gb].reshape(3, 3); return d.xpos[self.gb] + R @ self.g_loc, R
    def res(self, q, p, radiale, w_rad=0.3, verticale=None, w_oriz=1.0):
        P, R = self.fk(q); a = -R[:, 2]; x = R[:, 0]
        r = [*(P - p) * 10, w_oriz * a[2], self.w_dita * x[2]]                      # posizione (dm), avvicinamento orizzontale, dita alla stessa altezza
        if radiale is not None: r.append(w_rad * (1 - a @ radiale))
        if verticale is not None: r.extend(self.w_vert * (R @ self.asse_loc - verticale))
        if self._q0 is not None: r.extend(0.02 * (q - self._q0))          # continuita': niente salti di giunto
        return np.array(r)
    def risolvi(self, p, q0=None, radiale=None, semi=8, verticale=None, w_oriz=1.0):
        if radiale is None:
            radiale = np.array([p[0] - self.base[0], p[1] - self.base[1], 0]); radiale /= np.linalg.norm(radiale)
        self._q0 = q0; best = None; seeds = ([q0] if q0 is not None else []) + [self.lo + (self.hi - self.lo) * np.random.default_rng(s).random(5) for s in range(semi)]
        for s in seeds:
            r = least_squares(self.res, np.clip(s, self.lo + 1e-3, self.hi - 1e-3), bounds=(self.lo, self.hi), args=(p, radiale, self.w_rad, verticale, w_oriz), xtol=1e-10, ftol=1e-10)
            if best is None or r.cost < best.cost: best = r
            if q0 is not None and r.cost < 1e-8: break
        self._q0 = None; P, R = self.fk(best.x)
        return best.x, np.linalg.norm(P - p), dict(avv_z=(-R[:, 2])[2], dita_z=R[0, 0] * 0 + R[2, 0], su=R[:, 1])
