"""Backend MuJoCo LOCALE (V7): simulazione fisica sul PC, gratis, senza cloud, senza robot.

- Muove il SO-101 della scena so101_bere_v7 con i SUOI attuatori in posizione (kp/kv del modello),
  interpolando i giunti tra un waypoint e il successivo nella durata decisa dal Motion Agent.
- Il bicchiere è un corpo libero: si muove SOLO se la pinza lo tiene davvero.
  Nessun weld, nessun teletrasporto (regola del progetto).
- Dopo la presa controlla che il bicchiere sia ancora nella pinza: se cade -> errore (onesto).
- supports_collision_check: "sweep" cinematico (senza fisica) di tutto il piano PRIMA di muovere:
  contatti tra il braccio e il resto della scena (persona, tavolo, altri bicchieri, bottiglia),
  e lunghezza del percorso della pinza per ogni passo (per la velocità reale, R4).
- Video opzionale (ffmpeg) e finestra opzionale (mujoco.viewer).

LIMITI ONESTI: nello sweep il bicchiere resta sul tavolo, quindi non si controlla l'urto
bicchiere-viso durante il trasporto; la fisica della presa è quella del modello MuJoCo,
non quella del robot vero.
"""
from __future__ import annotations

import os
import shutil
import subprocess

import numpy as np

from backends.base import RobotBackend

ROBOT_BODIES = {"base", "shoulder", "upper_arm", "lower_arm", "wrist", "gripper", "camera_mount",
                "moving_jaw_so101_v1"}
JOINTS6 = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]


class MuJoCoBackend(RobotBackend):
    name = "mujoco"
    label = "local MuJoCo simulation (no robot, no cloud)"
    supports_collision_check = True

    def __init__(self, scene_xml: str, target_body: str = "bicchiere_acqua", video: str = "",
                 viewer: bool = False, real_time: bool = False, max_penetration_m: float = 0.002,
                 max_disturbance_m: float = 0.01, grasp_center=None, glass_height_m: float = 0.09,
                 max_lip_compression_m: float = 0.008,
                 hold_tolerance_m: float = 0.04, joint_tolerance_rad: float = 0.15, fps: int = 30,
                 camera: str = "vista_video", verbose: bool = False, water_cfg: dict | None = None,
                 water_slices: int = 40):
        import mujoco
        self.mj = mujoco
        # V8.1: la scena viene letta e le si AGGIUNGONO (solo in memoria, il file non cambia) dischi d'acqua
        # orizzontali, solo grafica (niente collisioni, niente massa): l'acqua resta in piano quando il bicchiere si inclina
        spec = mujoco.MjSpec.from_file(os.path.expanduser(scene_xml))
        self.n_slices = water_slices
        for k in range(water_slices):
            b = spec.worldbody.add_body(name=f"cb_acqua_{k}", mocap=True, pos=[0, 0, -1])
            b.add_geom(type=mujoco.mjtGeom.mjGEOM_CYLINDER, size=[0.02, 0.001, 0], rgba=[0.55, 0.78, 1.0, 0.55],
                       contype=0, conaffinity=0, group=2)
        self.m = spec.compile()
        self.d = mujoco.MjData(self.m)
        self.verbose = verbose
        self.max_pen = max_penetration_m
        self.max_disturb = max_disturbance_m
        self.H = glass_height_m
        self.max_lip = max_lip_compression_m
        from motion.so101_ik import G_LOC
        self.g_held = np.asarray(grasp_center if grasp_center is not None else G_LOC, float)
        # V8: viso (4 facce), labbro morbido, testa
        self.faces = {f: mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_ACTUATOR, "faccia_" + f)
                      for f in ("chiusa", "mezza", "aperta", "sorriso")}
        self.faces = {f: a for f, a in self.faces.items() if a >= 0}
        lj = mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_JOINT, "labbro_x")
        self.lip_adr = self.m.jnt_qposadr[lj] if lj >= 0 else None
        self.lip_body = mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_BODY, "labbro")
        self.face_bodies = {mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_BODY, b) for b in
                            ("persona", "viso_chiusa", "viso_mezza", "viso_aperta", "viso_sorriso")} - {-1}
        self.face_now = "chiusa"
        self.lip_sid = mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_SITE, "labbro")
        self.R_glass = 0.030
        self.max_lip_seen = 0.0
        self.hold_tol = hold_tolerance_m
        self.joint_tol = joint_tolerance_rad
        self.qadr = [self.m.jnt_qposadr[mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_JOINT, j)] for j in JOINTS6]
        self.act = [mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_ACTUATOR, j) for j in JOINTS6]
        self.target = mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_BODY, target_body)
        self.target_name = target_body
        self._setup_water(water_cfg or {})
        self.gripper_body = mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_BODY, "gripper")
        self.robot_ids = {mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_BODY, b) for b in ROBOT_BODIES} - {-1}
        self.executed: list[str] = []
        self.stopped = False
        self.holding = False
        self.report: dict = {}
        from motion.kinematics import HOME
        home = list(HOME) + [1.0]
        for a, j, v in zip(self.qadr, self.act, home):
            self.d.qpos[a] = v
            self.d.ctrl[j] = v
        mujoco.mj_forward(self.m, self.d)
        self.ctrl = np.array(home, float)
        self.settle(1.0)
        self.glass_start = self.glass_center()
        # oggetti liberi della scena (bottiglia, altri bicchieri...): NON devono muoversi
        self.free_bodies = {}
        for j in range(self.m.njnt):
            if self.m.jnt_type[j] == mujoco.mjtJoint.mjJNT_FREE:
                b = self.m.jnt_bodyid[j]
                if b != self.target:
                    self.free_bodies[mujoco.mj_id2name(self.m, mujoco.mjtObj.mjOBJ_BODY, b)] = b
        self.free_start = {n: self.d.xpos[b].copy() for n, b in self.free_bodies.items()}
        # video / finestra
        self.video_path = os.path.expanduser(video) if video else ""
        self.fps, self.camera = fps, camera
        self.renderer, self.viewer, self.real_time = None, None, real_time
        self.n_frames, self.ffmpeg, self.video_note = 0, None, ""
        if self.video_path:
            if shutil.which("ffmpeg") is None:
                self.video_note = "ffmpeg non trovato: video non salvato (sudo apt install ffmpeg)"
            else:
                self.renderer = mujoco.Renderer(self.m, 480, 640)
                os.makedirs(os.path.dirname(self.video_path) or ".", exist_ok=True)
                self.ffmpeg = subprocess.Popen(
                    ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "640x480",
                     "-r", str(fps), "-i", "-", "-pix_fmt", "yuv420p", self.video_path], stdin=subprocess.PIPE)
        if viewer:
            import mujoco.viewer
            self.viewer = mujoco.viewer.launch_passive(self.m, self.d)

    # ---------------- utilità ----------------
    def clock(self) -> float:
        """Tempo SIMULATO (s): il Safety Controller misura timeout e watchdog con questo."""
        return float(self.d.time)

    def q6(self) -> np.ndarray:
        return np.array([self.d.qpos[a] for a in self.qadr])

    def glass_center(self) -> np.ndarray:
        """Centro GEOMETRICO del bicchiere (mondo): l'origine del corpo è sul fondo, + metà altezza lungo l'asse."""
        return self.d.xpos[self.target] + self.d.xmat[self.target].reshape(3, 3)[:, 2] * self.H / 2

    # ---------------- V8.1 acqua ----------------
    def _setup_water(self, wc: dict) -> None:
        """Nasconde il cilindro d'acqua rigido del bicchiere e prepara il modello GlassWater."""
        from motion.water import GlassWater
        mj = self.mj
        old = [g for g in range(self.m.ngeom) if self.m.geom_bodyid[g] == self.target
               and self.m.geom_type[g] == mj.mjtGeom.mjGEOM_CYLINDER and self.m.geom_contype[g] == 0
               and self.m.geom_rgba[g][3] > 0]
        bottom, radius = wc.get("bottom_m"), wc.get("radius_m")
        if old:
            g = old[0]
            bottom = float(self.m.geom_pos[g][2] - self.m.geom_size[g][1]) if bottom is None else bottom
            radius = float(self.m.geom_size[g][0]) if radius is None else radius
            self.water_rgba = self.m.geom_rgba[g].copy()
            self.scene_level = float(self.m.geom_pos[g][2] + self.m.geom_size[g][1])
            self.m.geom_rgba[g][3] = 0.0                       # nascosto (resta nel modello, senza massa)
        else:
            self.water_rgba, self.scene_level = np.array([0.55, 0.78, 1.0, 0.55]), None
        self.water = GlassWater(wc.get("fill_level_m", self.scene_level), wc.get("rim_m", self.H), bottom, radius,
                                wc.get("max_sip_ml"))
        self.water_mocap = [self.m.body_mocapid[mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, f"cb_acqua_{k}")]
                            for k in range(self.n_slices)]
        self.water_geoms = [self.m.body_geomadr[mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, f"cb_acqua_{k}")]
                            for k in range(self.n_slices)]
        for g in self.water_geoms:
            self.m.geom_rgba[g] = self.water_rgba

    def _update_water(self) -> None:
        """Mette i dischi d'acqua: orizzontali, dal punto più basso dell'acqua fino alla superficie.
        V8.2: ogni disco non è più centrato sull'asse ma nel MEZZO della zona d'acqua a quell'altezza
        (fra il fondo inclinato e la parete), così anche l'angolo basso del bicchiere inclinato è pieno.
        Ogni disco viene poi ristretto finché tutto il suo bordo sta dentro il vetro e sotto il bordo."""
        w = self.water
        c = self.d.xpos[self.target]
        a = self.d.xmat[self.target].reshape(3, 3)[:, 2]
        if a[2] < 0.3:                                       # bicchiere quasi sdraiato: non disegnare
            for g in self.water_geoms:
                self.m.geom_size[g][0] = 0.0
            return
        sin_t = float(np.sqrt(max(0.0, 1 - a[2] ** 2)))
        cos_t = float(a[2])
        u = np.array([a[0], a[1], 0.0]) / sin_t if sin_t > 1e-4 else np.array([1.0, 0.0, 0.0])
        z_surf = c[2] + cos_t * w.level
        z_low = c[2] + cos_t * w.bottom - w.R * sin_t
        n = self.n_slices
        dz = max(z_surf - z_low, 1e-4) / n
        ang = np.linspace(0, 2 * np.pi, 24, endpoint=False)
        v = np.cross(a, u)
        v = v / (np.linalg.norm(v) or 1.0)                    # orizzontale, perpendicolare a u
        for k, (mid, g) in enumerate(zip(self.water_mocap, self.water_geoms)):
            z = z_low + (k + 0.5) * dz
            s_ax = (z - c[2]) / cos_t
            A = w.R / cos_t                                   # semiasse lungo dell'ellisse orizzontale
            x0, x1 = -A, A
            if sin_t > 1e-4:                                  # fondo e bordo tagliano l'ellisse lungo u
                x0 = max(x0, (w.bottom - s_ax) / sin_t)
                x1 = min(x1, (w.rim - s_ax) / sin_t)
            if x1 <= x0:
                self.m.geom_size[g][0] = 0.0
                self.d.mocap_pos[mid] = [0, 0, -1]
                continue
            xc = 0.5 * (x0 + x1)
            p0 = c + a * s_ax + u * xc                        # centro del disco (orizzontale)
            r = min(0.5 * (x1 - x0), w.R)
            for _ in range(30):                               # restringi finché il bordo è dentro il vetro
                pts = p0 + r * (np.outer(np.cos(ang), u) + np.outer(np.sin(ang), v))
                rel = pts - c
                ax = rel @ a
                rad = np.linalg.norm(rel - np.outer(ax, a), axis=1)
                if rad.max() <= w.R + 1e-9 and ax.min() >= w.bottom - 1e-9 and ax.max() <= w.rim + 1e-9:
                    break
                r *= 0.95
            self.d.mocap_pos[mid] = p0
            self.d.mocap_quat[mid] = [1, 0, 0, 0]
            self.m.geom_size[g][0] = max(0.0, r)
            self.m.geom_size[g][1] = dz / 2
        self.mj.mj_kinematics(self.m, self.d)

    def drink_summary(self) -> dict:
        return self.water.summary()

    def glass_tilt_deg(self) -> float:
        z = self.d.xmat[self.target].reshape(3, 3)[2, 2]
        return float(np.degrees(np.arccos(np.clip(z, -1, 1))))

    def rim_to_lip(self) -> float:
        """Distanza (m) tra il punto del bordo verso la persona e il punto 'labbro' della scena."""
        if self.lip_sid < 0:
            return float("nan")
        self.lip_site = self.d.site_xpos[self.lip_sid].copy()
        ax = self.d.xmat[self.target].reshape(3, 3)[:, 2]
        to = self.lip_site - self.glass_center()
        to[2] = 0.0
        n = to - (to @ ax) * ax
        n /= (np.linalg.norm(n) or 1.0)
        rim = self.glass_center() + ax * self.H / 2 + self.R_glass * n
        return float(np.linalg.norm(rim - self.lip_site))

    def lip_compression(self) -> float:
        """Quanto il labbro inferiore è spinto indietro (m). 0 = non toccato."""
        return 0.0 if self.lip_adr is None else max(0.0, -float(self.d.qpos[self.lip_adr]))

    def set_face(self, f: str) -> None:
        """Come faccia() di ciclo_bere.py: la faccia scelta a 0, le altre -0.02 (nascoste)."""
        if f in self.faces:
            for g, a in self.faces.items():
                self.d.ctrl[a] = 0.0 if g == f else -0.02
            self.face_now = f

    def face_touched(self) -> str:
        """Nome di cosa del viso (escluso il labbro inferiore) viene toccato da braccio o bicchiere."""
        glass_root = self.m.body_rootid[self.target]
        for c in self.d.contact[:self.d.ncon]:
            if c.dist > -self.max_pen:
                continue
            b1, b2 = self.m.geom_bodyid[c.geom1], self.m.geom_bodyid[c.geom2]
            for x, y in ((b1, b2), (b2, b1)):
                if x in self.face_bodies and (y in self.robot_ids or self.m.body_rootid[y] == glass_root):
                    return self.mj.mj_id2name(self.m, self.mj.mjtObj.mjOBJ_BODY, x)
            for x, y in ((b1, b2), (b2, b1)):
                if x == self.lip_body and y in self.robot_ids:
                    return "labbro (toccato dalla pinza)"
        return ""

    def grasp_point(self) -> np.ndarray:
        """Dove dovrebbe essere il centro del bicchiere tenuto (g_held nel sistema della pinza), nel mondo."""
        R = self.d.xmat[self.gripper_body].reshape(3, 3)
        return self.d.xpos[self.gripper_body] + R @ self.g_held

    def glass_in_gripper(self) -> float:
        """Distanza tra il centro del bicchiere e il punto di presa (m)."""
        return float(np.linalg.norm(self.glass_center() - self.grasp_point()))

    def disturbed(self) -> tuple[str, float]:
        """Oggetto della scena spostato di più (nome, metri). Serve a scoprire urti NON previsti."""
        worst, dmax = "", 0.0
        for n, b in self.free_bodies.items():
            dd = float(np.linalg.norm(self.d.xpos[b] - self.free_start[n]))
            if dd > dmax:
                worst, dmax = n, dd
        return worst, dmax

    def settle(self, seconds: float) -> None:
        for _ in range(int(seconds / self.m.opt.timestep)):
            self.mj.mj_step(self.m, self.d)

    def _frame(self, t: float) -> None:
        """Un fotogramma ogni 1/fps secondi di simulazione, mandato SUBITO a ffmpeg (niente RAM)."""
        if self.ffmpeg is not None and t >= self.n_frames / self.fps:
            self._update_water()
            self.renderer.update_scene(self.d, self.camera)
            self.ffmpeg.stdin.write(self.renderer.render().tobytes())
            self.n_frames += 1
        if self.viewer is not None and t - getattr(self, "_last_sync", -1.0) >= 1 / 60:
            self._last_sync = t
            self._update_water()
            self.viewer.sync()            # ~60 volte al secondo, non a ogni passo di fisica (era lentissimo)

    # ---------------- R8: controllo collisioni (senza fisica) ----------------
    def sweep(self, waypoints: list[dict], substeps: int = 12) -> dict:
        """Previsione cinematica (senza fisica) di tutto il piano, PRIMA di muovere.
        Dal passo 'grasp_glass' al 'release_glass' il bicchiere viene messo nella posizione che avrebbe
        se tenuto dalla pinza (solo in questa COPIA di previsione: la simulazione vera resta fisica),
        così si vedono anche gli urti DEL BICCHIERE trasportato (es. contro la bottiglia)."""
        mj = self.mj
        d = mj.MjData(self.m)
        d.qpos[:] = self.d.qpos
        mj.mj_forward(self.m, d)
        jt = [j for j in range(self.m.njnt) if self.m.jnt_bodyid[j] == self.target
              and self.m.jnt_type[j] == mj.mjtJoint.mjJNT_FREE]
        gadr = self.m.jnt_qposadr[jt[0]] if jt else None
        glass_ids = {b for b in range(self.m.nbody) if self.m.body_rootid[b] == self.m.body_rootid[self.target]}
        rel = None                          # posa del bicchiere nel sistema della pinza, fissata alla presa
        hits, paths, prev, holding = [], {}, None, False
        start = self.q6()
        if waypoints and waypoints[0].get("carry_from_start") and gadr is not None:
            # V9.1: il bicchiere è GIÀ in mano (ritorno dopo uno stop): posa relativa presa da adesso
            Rg, pg = d.xmat[self.gripper_body].reshape(3, 3), d.xpos[self.gripper_body]
            rel = (Rg.T @ (d.xpos[self.target] - pg), Rg.T @ d.xmat[self.target].reshape(3, 3))
            holding = True
        for wp in waypoints:
            if not wp.get("joints"):
                return {"collisions": [f"{wp['name']}: no joints (MuJoCo needs the IK plan)"], "tip_path_m": {}}
            q1 = np.array([wp["joints"][j] for j in JOINTS6])
            q0 = start if prev is None else prev
            if wp["name"] == "grasp_glass" and gadr is not None:
                for a, v in zip(self.qadr, q1):
                    d.qpos[a] = v
                mj.mj_forward(self.m, d)
                Rg, pg = d.xmat[self.gripper_body].reshape(3, 3), d.xpos[self.gripper_body]
                Rb = d.xmat[self.target].reshape(3, 3)
                rel = (Rg.T @ (d.xpos[self.target] - pg), Rg.T @ Rb)
                holding = True
            L, last = 0.0, None
            for k in range(1, substeps + 1):
                q = q0 + (q1 - q0) * k / substeps
                for a, v in zip(self.qadr, q):
                    d.qpos[a] = v
                if holding and rel is not None:
                    mj.mj_kinematics(self.m, d)
                    Rg, pg = d.xmat[self.gripper_body].reshape(3, 3), d.xpos[self.gripper_body]
                    pos, R = pg + Rg @ rel[0], Rg @ rel[1]
                    quat = np.zeros(4)
                    mj.mju_mat2Quat(quat, R.flatten())
                    d.qpos[gadr:gadr + 3], d.qpos[gadr + 3:gadr + 7] = pos, quat
                mj.mj_forward(self.m, d)
                tip = d.xpos[self.gripper_body].copy()
                if last is not None:
                    L += float(np.linalg.norm(tip - last))
                last = tip
                for c in d.contact[:d.ncon]:
                    if c.dist > -self.max_pen:
                        continue
                    b1, b2 = self.m.geom_bodyid[c.geom1], self.m.geom_bodyid[c.geom2]
                    n1 = mj.mj_id2name(self.m, mj.mjtObj.mjOBJ_BODY, b1)
                    n2 = mj.mj_id2name(self.m, mj.mjtObj.mjOBJ_BODY, b2)
                    r1, r2 = b1 in self.robot_ids, b2 in self.robot_ids
                    g1, g2 = b1 in glass_ids, b2 in glass_ids
                    if (r1 and r2) or (g1 and g2) or (r1 and g2) or (r2 and g1):
                        continue                 # robot-robot, bicchiere-bicchiere, pinza-bicchiere: previsti
                    if r1 or r2:
                        rname, oname = (n1, n2) if r1 else (n2, n1)
                        if rname == "base" and oname in ("tavolo", "world"):
                            continue             # la base è appoggiata al tavolo
                        hits.append(f"{wp['name']}: {rname} <-> {oname} ({c.dist * 1000:.1f} mm)")
                    elif holding and (g1 or g2):
                        oname = n2 if g1 else n1
                        if oname in ("tavolo", "world") and wp["name"] in ("grasp_glass", "lift_glass",
                                                                           "place_glass", "release_glass"):
                            continue             # appoggiato / sollevato dal tavolo
                        if oname == "labbro" and (wp.get("requires_mouth_open") or wp.get("leaving_lip")):
                            continue             # V8: il bordo DEVE appoggiarsi al labbro inferiore (morbido);
                                                 # V9.1: nel ritorno può staccarsi da lì
                        hits.append(f"{wp['name']}: carried glass <-> {oname} ({c.dist * 1000:.1f} mm)")
            paths[wp["name"]] = round(L, 4)
            prev = q1
            if wp["name"] == "release_glass":
                holding = False
        return {"collisions": sorted(set(hits)), "tip_path_m": paths}

    def check_collisions(self, waypoints: list[dict]) -> list[str]:
        return self.sweep(waypoints)["collisions"]

    # ---------------- esecuzione fisica ----------------
    def run_step(self, wp: dict) -> dict:
        if self.stopped:
            return {"ok": False, "error": "backend stopped"}
        if not wp.get("joints"):
            return {"ok": False, "error": f"{wp['name']}: no joints (MuJoCo needs the IK plan)"}
        target = np.array([wp["joints"][j] for j in JOINTS6])
        start = self.ctrl.copy()
        if wp.get("face"):
            self.set_face(wp["face"])
        T = float(wp.get("duration_s") or 1.0)
        n = max(1, int(T / self.m.opt.timestep))
        lev0 = lev1 = self.water.level
        if wp.get("sip") and wp.get("hold_s"):
            tilt = self.glass_tilt_deg()                # inclinazione VERA del bicchiere, misurata
            self.water.drink(tilt, wp["sip"])
            lev1 = self.water.level
            self.water.level = lev0                     # scende piano piano durante l'attesa
        t0 = self.d.time
        import time as _t
        wall0 = _t.time()
        for i in range(1, n + 1):
            s = i / n
            s = s * s * (3 - 2 * s)                      # partenza e arrivo dolci
            self.ctrl = start + (target - start) * s
            if lev1 != lev0:
                self.water.level = lev0 + (lev1 - lev0) * (i / n)
            for j, v in zip(self.act, self.ctrl):
                self.d.ctrl[j] = v
            self.mj.mj_step(self.m, self.d)
            self._frame(self.d.time)
            if i % 20 == 0:
                lip = self.lip_compression()
                self.max_lip_seen = max(self.max_lip_seen, lip)
                if lip > self.max_lip:
                    self.stop()
                    return {"ok": False, "error": f"lip pushed {lip * 1000:.1f} mm during {wp['name']} "
                                                  f"(max {self.max_lip * 1000:.0f} mm)"}
                touched = self.face_touched()
                if touched:
                    self.stop()
                    return {"ok": False, "error": f"face touched during {wp['name']}: {touched}"}
                who, dd = self.disturbed()
                if dd > self.max_disturb:
                    self.stop()
                    return {"ok": False, "error": f"unexpected collision during {wp['name']}: "
                                                  f"{who} moved {dd * 1000:.0f} mm"}
            if self.real_time:
                lag = (self.d.time - t0) - (_t.time() - wall0)
                if lag > 0.01:
                    _t.sleep(lag)
            if self.stopped:
                self._after_stop()
                return {"ok": False, "error": "stopped during motion"}
        self.settle(0.2)
        err = float(np.max(np.abs(self.q6()[:5] - target[:5])))
        if wp["name"] == "grasp_glass":
            self.holding = True
        if wp["name"] == "release_glass":
            self.holding = False
            off = self.glass_center() - self.glass_start
            self.report["glass_back_on_table"] = {"offset_xy_mm": round(float(np.linalg.norm(off[:2])) * 1000, 1),
                                                  "offset_z_mm": round(float(off[2]) * 1000, 1)}
        d_hold = self.glass_in_gripper()
        gz = float(self.glass_center()[2])
        self.report[wp["name"]] = {"joint_error_rad": round(err, 3), "glass_to_grasp_point_m": round(d_hold, 3),
                                   "glass_z_m": round(gz, 3), "tilt_deg": round(self.glass_tilt_deg(), 1),
                                   "lip_mm": round(self.lip_compression() * 1000, 1), "face": self.face_now,
                                   "rim_to_lip_mm": round(self.rim_to_lip() * 1000, 1)}
        if self.verbose:
            print(f"    [mujoco] {wp['name']:<15} giunti {err:.3f} rad, bicchiere-presa {d_hold * 1000:3.0f} mm,"
                  f" z {gz:.3f} m, inclinato {self.glass_tilt_deg():4.1f} gradi"
                  + (f", bordo-labbro {self.rim_to_lip() * 1000:4.1f} mm, labbro spinto {self.lip_compression() * 1000:.1f} mm,"
                     f" faccia {self.face_now}" if wp.get("near_person") else ""))
        if self.holding and wp["name"] != "grasp_glass" and d_hold > self.hold_tol:
            return {"ok": False, "error": f"glass not held after {wp['name']} ({d_hold * 1000:.0f} mm from gripper)"}
        if err > self.joint_tol and wp["name"] not in ("grasp_glass", "place_glass"):
            return {"ok": False, "error": f"{wp['name']}: joints not reached ({err:.2f} rad)"}
        self.executed.append(wp["name"])
        return {"ok": True}

    def stop(self) -> None:
        """Ferma il braccio dove si trova (tiene la posizione attuale). Può arrivare da un altro thread
        (V9: StopMonitor) mentre run_step sta muovendo il braccio: run_step se ne accorge al passo dopo."""
        first = not self.stopped
        self.stopped = True
        self._hold()
        if first:
            self.stop_info = {"sim_t": round(float(self.d.time), 3),
                              "tip_at_stop": self.d.xpos[self.gripper_body].copy()}

    def _hold(self) -> None:
        q = self.q6()
        self.ctrl = q
        for j, v in zip(self.act, q):
            self.d.ctrl[j] = v

    def _after_stop(self) -> None:
        """Il braccio tiene la posizione: misura quanto si sposta ancora la pinza nei 0,5 s dopo lo stop."""
        self._hold()
        for _ in range(int(0.5 / self.m.opt.timestep)):
            self.mj.mj_step(self.m, self.d)
            self._frame(self.d.time)
        info = getattr(self, "stop_info", None) or {"sim_t": round(float(self.d.time), 3),
                                                    "tip_at_stop": self.d.xpos[self.gripper_body].copy()}
        drift = float(np.linalg.norm(self.d.xpos[self.gripper_body] - info["tip_at_stop"]))
        self.stop_info = {"sim_t": info["sim_t"], "drift_after_stop_mm": round(drift * 1000, 1),
                          "glass_in_gripper_mm": round(self.glass_in_gripper() * 1000, 1) if self.holding else None,
                          "glass_tilt_deg": round(self.glass_tilt_deg(), 1)}

    def set_joints(self, q6, holding: bool = False) -> None:
        """V10 (gemello del robot vero): mette il modello nei giunti MISURATI. Se il robot tiene il bicchiere,
        il bicchiere del modello va nella pinza (centro = g_held, asse = asse y della pinza, come misurato)."""
        mj = self.mj
        for a, v in zip(self.qadr, q6):
            self.d.qpos[a] = v
        self.ctrl = np.array(q6, float)
        for j, v in zip(self.act, q6):
            self.d.ctrl[j] = v
        mj.mj_kinematics(self.m, self.d)
        jt = [j for j in range(self.m.njnt) if self.m.jnt_bodyid[j] == self.target
              and self.m.jnt_type[j] == mj.mjtJoint.mjJNT_FREE]
        if holding and jt:
            R = self.d.xmat[self.gripper_body].reshape(3, 3)
            center = self.d.xpos[self.gripper_body] + R @ self.g_held
            axis = R[:, 1] / np.linalg.norm(R[:, 1])
            z = np.array([0.0, 0.0, 1.0])
            v = np.cross(z, axis)
            s_, c_ = np.linalg.norm(v), float(z @ axis)
            quat = np.array([1.0, 0, 0, 0]) if s_ < 1e-9 else np.r_[np.cos(np.arctan2(s_, c_) / 2),
                                                                     np.sin(np.arctan2(s_, c_) / 2) * v / s_]
            adr = self.m.jnt_qposadr[jt[0]]
            self.d.qpos[adr:adr + 3] = center - axis * self.H / 2
            self.d.qpos[adr + 3:adr + 7] = quat
        self.holding = holding
        mj.mj_forward(self.m, self.d)

    def rearm(self) -> None:
        """V9.1: dopo "riprendi" il backend può muoversi di nuovo (solo per un piano nuovo approvato)."""
        self.stopped = False

    def state(self) -> dict:
        """V9.1: dove si trova DAVVERO il braccio adesso (per pianificare il ritorno sicuro)."""
        from motion.so101_ik import G_LOC
        R = self.d.xmat[self.gripper_body].reshape(3, 3)
        q = self.q6()
        return {"joints": [float(x) for x in q[:5]], "gripper": float(q[5]), "holding": bool(self.holding),
                "glass_center_world": [float(x) for x in self.glass_center()],
                "glass_tilt_deg": round(self.glass_tilt_deg(), 1),
                "free_point_world": [float(x) for x in self.d.xpos[self.gripper_body] + R @ G_LOC]}

    def at_home(self, tol: float = 0.08) -> bool:
        """R15: il braccio è nella posizione di partenza, a mani vuote?"""
        from motion.kinematics import HOME
        return (not self.holding) and float(np.max(np.abs(self.q6()[:5] - np.array(HOME)))) < tol

    def close(self) -> str:
        """Chiude finestra e video. Restituisce il percorso del video o un avviso."""
        if self.viewer is not None:
            try:
                self.viewer.close()
            except Exception:
                pass
            self.viewer = None
        if self.ffmpeg is not None:
            self.ffmpeg.stdin.close()
            self.ffmpeg.wait()
            return f"{self.video_path} ({self.n_frames} fotogrammi)"
        return self.video_note
