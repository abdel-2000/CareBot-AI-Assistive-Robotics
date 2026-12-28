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
        self._add_table_graphics(spec)                       # V11.2: marker ArUco + bordo tavolo (solo grafica)
        self.m = spec.compile()
        self.d = mujoco.MjData(self.m)
        self.verbose = verbose
        self.log_distances = True
        self.max_grasp_block = 0.08          # V11.2: rad; sopra = presa bloccata -> STOP (backend_mujoco.max_grasp_block_rad)
        self.traj: list = []                 # V11.2: traiettoria ESEGUITA (t simulato, fase, 6 giunti) per Cyberwave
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
        self.base_body = mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_BODY, "base")          # V11.11
        self._setup_distance_geoms()                     # V11.2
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
            self.overlay_text = False                     # V11.4: scritte nascoste all'avvio
            # V11.4: tasto 9 = mostra/nascondi le scritte del disegno (solo grafica)
            self.viewer = mujoco.viewer.launch_passive(self.m, self.d, key_callback=self._on_key)

    # ---------------- V11.2: distanze (gripper, bicchiere, bordo, bocca, ostacoli) ----------------
    def _setup_distance_geoms(self) -> None:
        m = self.m
        coll = lambda g: (m.geom_contype[g] | m.geom_conaffinity[g]) != 0
        target_root = m.body_rootid[self.target]
        # base e spalla sono montate SUL tavolo (2,4 cm dal piano anche in HOME, girano sul posto): escluse,
        # altrimenti la "distanza dagli ostacoli" sarebbe sempre quella e rallenterebbe tutto senza motivo
        fixed = {self.mj.mj_name2id(m, self.mj.mjtObj.mjOBJ_BODY, b) for b in ("base", "shoulder")}
        self.robot_geoms = [g for g in range(m.ngeom) if m.geom_bodyid[g] in self.robot_ids and coll(g)
                            and m.geom_bodyid[g] not in fixed]
        self.obstacle_geoms = [g for g in range(m.ngeom) if m.geom_bodyid[g] not in self.robot_ids and coll(g)
                               and m.body_rootid[m.geom_bodyid[g]] != target_root and m.geom_bodyid[g] != 0
                               or (m.geom_bodyid[g] == 0 and coll(g) and m.geom_type[g] != self.mj.mjtGeom.mjGEOM_PLANE)]

    def _geom_label(self, g: int) -> str:
        mj = self.mj
        n = mj.mj_id2name(self.m, mj.mjtObj.mjOBJ_GEOM, g)
        b = mj.mj_id2name(self.m, mj.mjtObj.mjOBJ_BODY, self.m.geom_bodyid[g])
        return n or b or f"geom{g}"

    def obstacle_distance(self, d=None, distmax: float = 0.15) -> tuple[float, str]:
        """Distanza minima (m) fra le geometrie di collisione del robot e gli ostacoli simulati
        (tavolo, persona, altri bicchieri; NON il bicchiere da prendere). distmax se più lontani."""
        d = d if d is not None else self.d
        best, who = distmax, ""
        fromto = np.zeros(6)
        for g1 in self.robot_geoms:
            for g2 in self.obstacle_geoms:
                dist = self.mj.mj_geomDistance(self.m, d, g1, g2, best, fromto)
                if dist < best:
                    best, who = dist, f"{self._geom_label(g1)}<->{self._geom_label(g2)}"
        return float(best), who

    def distances(self) -> dict:
        """Distanze SIMULATE adesso (m)."""
        gp, gc = self.grasp_point(), self.glass_center()
        ax = self.d.xmat[self.target].reshape(3, 3)[:, 2]
        rim = gc + ax * self.H / 2
        lip = self.d.site_xpos[self.lip_sid].copy() if self.lip_sid >= 0 else None
        o, who = self.obstacle_distance()
        r = lambda v: round(float(v), 4)
        return {"gripper_glass_m": r(np.linalg.norm(gp - gc)), "gripper_rim_m": r(np.linalg.norm(gp - rim)),
                "rim_lip_m": None if lip is None else r(self.rim_to_lip()),
                "gripper_lip_m": None if lip is None else r(np.linalg.norm(gp - lip)),
                "glass_lip_m": None if lip is None else r(np.linalg.norm(gc - lip)),
                "obstacle_min_m": r(o), "obstacle": who, "source": "simulato"}

    def plan_distances(self, waypoints: list[dict]) -> list[dict]:
        """Per ogni waypoint del PIANO: distanza minima robot-ostacoli con i giunti pianificati
        (copia dei dati: la simulazione non cambia)."""
        mj = self.mj
        d2 = mj.MjData(self.m)
        d2.qpos[:], d2.mocap_pos[:], d2.mocap_quat[:] = self.d.qpos, self.d.mocap_pos, self.d.mocap_quat
        out = []
        for wp in waypoints:
            if not wp.get("joints"):
                out.append({"name": wp["name"], "obstacle_min_m": None, "obstacle": ""})
                continue
            for a, j in zip(self.qadr, JOINTS6):
                if j in wp["joints"]:
                    d2.qpos[a] = wp["joints"][j]
            mj.mj_kinematics(self.m, d2)
            o, who = self.obstacle_distance(d2)
            out.append({"name": wp["name"], "obstacle_min_m": round(o, 4), "obstacle": who})
        return out

    # ---------------- V11.2: marker ArUco e bordo del tavolo (SOLO GRAFICA) ----------------
    def _add_table_graphics(self, spec) -> None:
        """4 corpi mocap con il disegno dei marker ArUco (DICT_4X4_50, ID0-3) + 4 bordi del tavolo.
        contype=conaffinity=0, nessuna massa: non toccano la fisica. Restano nascosti (z = -1) finché
        show_table() non li mette dove la camera dice che sono (trasformazione SIMULATA)."""
        mj = self.mj
        import tempfile
        self.marker_note = "plain"
        mats = []
        try:
            d = tempfile.mkdtemp(prefix="cb_aruco_")
            for k in range(4):
                path = os.path.join(d, f"aruco_{k}.png")
                _write_png_gray(path, _aruco_image(k))
                spec.add_texture(name=f"cb_aruco_tex_{k}", type=mj.mjtTexture.mjTEXTURE_2D, file=path)
                mt = spec.add_material(name=f"cb_aruco_mat_{k}")
                mt.textures[mj.mjtTextureRole.mjTEXROLE_RGB] = f"cb_aruco_tex_{k}"
                mats.append(f"cb_aruco_mat_{k}")
            self.marker_note = "aruco_texture"
        except Exception as exc:                              # MuJoCo vecchio: quadrati semplici
            self.marker_note = f"plain ({type(exc).__name__})"
            mats = []
        for k in range(4):
            b = spec.worldbody.add_body(name=f"cb_marker_{k}", mocap=True, pos=[0, 0, -1])
            g = b.add_geom(type=mj.mjtGeom.mjGEOM_BOX, size=[0.04, 0.04, 0.0006], contype=0, conaffinity=0,
                           group=2, mass=0, rgba=[1, 1, 1, 1] if mats else [0.1, 0.1, 0.1, 1])
            if mats:
                g.material = mats[k]
        # V11.4: camera virtuale "UGREEN view" (posa APPROSSIMATA, messa da set_overlay); tasti [ ] nel viewer
        cb = spec.worldbody.add_body(name="cb_cam_ugreen", mocap=True, pos=[0, 0, -1])
        cb.add_camera(name="ugreen_view", fovy=60.0)
        for k in range(4):
            b = spec.worldbody.add_body(name=f"cb_bordo_{k}", mocap=True, pos=[0, 0, -1])
            b.add_geom(type=mj.mjtGeom.mjGEOM_BOX, size=[0.1, 0.002, 0.0005], contype=0, conaffinity=0,
                       group=2, mass=0, rgba=[1.0, 0.75, 0.0, 0.9])

    def show_table(self, tbl: dict) -> None:
        """Mette marker e bordo del tavolo nel mondo (dal sistema della base). Solo grafica."""
        mj = self.mj
        b = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, "base")
        R, t = self.d.xmat[b].reshape(3, 3), self.d.xpos[b]
        yaw_base = float(np.arctan2(R[1, 0], R[0, 0]))
        yaw = yaw_base + float(tbl.get("yaw_rad", 0.0))
        q = [np.cos(yaw / 2), 0, 0, np.sin(yaw / 2)]
        w = [R @ np.array(p) + t for p in tbl["markers_m"]]
        top = self._table_top_z(w[0])
        for k, pw in enumerate(w):
            mid = self.m.body_mocapid[mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, f"cb_marker_{k}")]
            self.d.mocap_pos[mid] = [pw[0], pw[1], top + 0.0008]
            self.d.mocap_quat[mid] = q
            gid = self.m.body_geomadr[mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, f"cb_marker_{k}")]
            self.m.geom_size[gid][:2] = tbl.get("marker_cm", 6.0) / 200.0 * (128 / 96)   # bordo bianco incluso
        for k, (i, j) in enumerate(((0, 1), (1, 3), (3, 2), (2, 0))):
            a, c = w[i], w[j]
            mid_b = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, f"cb_bordo_{k}")
            mid = self.m.body_mocapid[mid_b]
            L = float(np.linalg.norm((c - a)[:2]))
            ang = float(np.arctan2(c[1] - a[1], c[0] - a[0]))
            self.d.mocap_pos[mid] = [(a[0] + c[0]) / 2, (a[1] + c[1]) / 2, top + 0.0006]
            self.d.mocap_quat[mid] = [np.cos(ang / 2), 0, 0, np.sin(ang / 2)]
            self.m.geom_size[self.m.body_geomadr[mid_b]][0] = L / 2
        mj.mj_kinematics(self.m, self.d)
        self.table_shown = {"markers_world": [[round(float(x), 4) for x in p] for p in w], "texture": self.marker_note}

    # ---------------- V11.4: disegno come la finestra UGREEN v3.4 (SOLO visualizzazione) ----------------
    def set_overlay(self, ov: dict) -> None:
        """Zona, contorni, griglia, etichette e legenda come geometrie di SOLA VISUALIZZAZIONE
        (scena del viewer / del video): non sono nel modello, quindi niente massa, collisioni o fisica.
        ov viene da vision/twin_overlay.build(): stessi dati della camera, stessa trasformazione, stessa mappa."""
        mj = self.mj
        b = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, "base")
        R, t = self.d.xmat[b].reshape(3, 3).copy(), self.d.xpos[b].copy()
        W = lambda p: R @ np.array(p, float) + t
        ref = W(ov["cells"][0]["p"]) if ov.get("cells") else W(ov["grid"][0]["a"])
        top = self._table_top_z(ref)
        yaw = float(np.arctan2(R[1, 0], R[0, 0])) + float(ov.get("yaw_rad", 0.0))
        Rz = lambda a: np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
        BOX = mj.mjtGeom.mjGEOM_BOX
        items = []

        def seg(a, bb, width, z, rgba):
            pa, pb = W(a), W(bb)
            L = float(np.linalg.norm((pb - pa)[:2]))
            ang = float(np.arctan2(pb[1] - pa[1], pb[0] - pa[0]))
            items.append((BOX, [L / 2 + width / 2, width / 2, 0.0002], [(pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2, top + z],
                          Rz(ang), rgba, ""))
        from vision.twin_overlay import GREEN, RED, YELLOW, ZONE_ALPHA
        for c in ov.get("cells", []):                                   # celle (sotto i marker)
            pw = W(c["p"])
            h = c["size_m"] / 2 * 0.999
            col = list(GREEN if c["ok"] else RED)
            col[3] = ZONE_ALPHA
            items.append((BOX, [h, h, 0.0002], [pw[0], pw[1], top + 0.0004], Rz(yaw), col, ""))
        for e in ov.get("edges", []):                                   # contorni: rosso sotto, verde sopra
            if not e["ok"]:
                seg(e["a"], e["b"], 0.0016, 0.0009, RED)
        for e in ov.get("edges", []):
            if e["ok"]:
                seg(e["a"], e["b"], 0.0016, 0.0010, GREEN)
        for g in ov.get("grid", []):                                    # griglia gialla
            col = list(YELLOW)
            col[3] = 0.55 if g["w"] == 1 else 0.95
            seg(g["a"], g["b"], 0.0007 * g["w"], 0.0011, col)
        for lab in ov.get("labels", []):                                # etichette sopra i bicchieri
            pw = W(lab["p"])
            h = lab.get("h_m", 0.15)
            z0 = top + 0.095                                            # sopra il bicchiere (alto 9 cm)
            zt = top + h - 0.04                                         # sotto l'ultima riga
            items.append((BOX, [0.0007, 0.0007, (zt - z0) / 2], [pw[0], pw[1], (z0 + zt) / 2], np.eye(3),
                          lab["cup_color"], "", "text"))               # linea che collega etichetta e bicchiere
            for k, (text, col) in enumerate(lab["lines"]):
                items.append((BOX, [0.003, 0.003, 0.003], [pw[0], pw[1], top + h - 0.017 * k], Rz(yaw), col,
                              "  " + text, "text"))
        for lg in ov.get("legend", []):                                 # legenda
            pw = W(lg["p"])
            col = lg["color"] or [0.6, 0.6, 0.6, 0.0]
            items.append((BOX, [0.006, 0.006, 0.0015], [pw[0], pw[1], top + 0.05], Rz(yaw), col, "  " + lg["text"],
                          "text"))
        self.overlay_items = items
        self.overlay_note = ov.get("camera", {}).get("note", "")
        # camera virtuale (posa approssimata)
        cam = ov.get("camera")
        if cam:
            pos, tgt = W(cam["pos"]), W(cam["target"])
            f = (tgt - pos) / (np.linalg.norm(tgt - pos) or 1.0)
            right = np.cross(f, [0, 0, 1.0])
            right /= (np.linalg.norm(right) or 1.0)
            up = np.cross(right, f)
            q = np.zeros(4)
            mj.mju_mat2Quat(q, np.column_stack([right, up, -f]).flatten())
            mid = self.m.body_mocapid[mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, "cb_cam_ugreen")]
            self.d.mocap_pos[mid], self.d.mocap_quat[mid] = pos, q
            mj.mj_kinematics(self.m, self.d)
            mj.mj_camlight(self.m, self.d)                  # posa della camera aggiornata subito
        if self.viewer is not None and hasattr(self.viewer, "user_scn"):
            with self.viewer.lock():
                self.viewer.user_scn.ngeom = 0
                self._draw_into(self.viewer.user_scn)
                if not getattr(self, "_ugreen_view_set", False):          # prima volta: vista "UGREEN view"
                    self.viewer.cam.type = mj.mjtCamera.mjCAMERA_FIXED
                    self.viewer.cam.fixedcamid = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_CAMERA, "ugreen_view")
                    self._ugreen_view_set = True

    def _on_key(self, key: int) -> None:
        """Thread del viewer: cambia solo un flag; il ridisegno lo fa il thread principale/gemello."""
        if key == ord("9"):
            self.overlay_text = not getattr(self, "overlay_text", False)
            self._overlay_dirty = True

    def refresh_overlay(self) -> None:
        """Ridisegna le geometrie di sola grafica nel viewer (dopo il tasto 9)."""
        self._overlay_dirty = False
        if self.viewer is not None and hasattr(self.viewer, "user_scn"):
            with self.viewer.lock():
                self.viewer.user_scn.ngeom = 0
                self._draw_into(self.viewer.user_scn)

    def _draw_into(self, scn) -> int:
        """Aggiunge le geometrie di sola visualizzazione a una scena (viewer o video).
        Le scritte (etichette, legenda e i loro segni) solo se overlay_text è attivo (tasto 9)."""
        n = 0
        text_on = getattr(self, "overlay_text", False)
        for typ, size, pos, mat, rgba, label, *kind in getattr(self, "overlay_items", []):
            if kind and kind[0] == "text" and not text_on:
                continue
            if scn.ngeom >= scn.maxgeom:
                break
            g = scn.geoms[scn.ngeom]
            self.mj.mjv_initGeom(g, typ, np.array(size, float), np.array(pos, float),
                                 np.array(mat, float).flatten(), np.array(rgba, np.float32))
            if label:
                g.label = label[:99]
            scn.ngeom += 1
            n += 1
        return n

    def _table_top_z(self, p_world) -> float:
        """Altezza del piano del tavolo sotto il punto (raggio verso il basso, solo geometrie con collisione)."""
        mj = self.mj
        gid = np.array([-1], dtype=np.int32)
        start = np.array([p_world[0], p_world[1], p_world[2] + 0.3])
        groups = np.array([1, 1, 0, 0, 0, 0], dtype=np.uint8)        # niente gruppo 2 (grafica) e 3
        dist = mj.mj_ray(self.m, self.d, start, np.array([0, 0, -1.0]), groups, 1, -1, gid)
        return float(start[2] - dist) if dist >= 0 else float(p_world[2])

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

    def lip_geometry(self, rim=None, lip=None, boxes: bool = True) -> dict:
        """V11.11: bordo del bicchiere rispetto al labbro inferiore, scomposto (mm):
        avanti = verso la persona (positivo = il bordo è OLTRE il punto del labbro), su = verticale, lato.
        Più la distanza minima (con segno: negativo = compenetrazione) tra il bicchiere e i box del viso."""
        if self.lip_sid < 0:
            return {}
        if lip is None:
            lip = self.d.site_xpos[self.lip_sid].copy()
        if rim is None:
            ax = self.d.xmat[self.target].reshape(3, 3)[:, 2]
            to = lip - self.glass_center()
            to[2] = 0.0
            n = to - (to @ ax) * ax
            n /= (np.linalg.norm(n) or 1.0)
            rim = self.glass_center() + ax * self.H / 2 + self.R_glass * n
        f = (lip - self.d.xpos[self.base_body]) if self.base_body >= 0 else (np.asarray(lip) - np.asarray(rim))
        f[2] = 0.0
        f /= (np.linalg.norm(f) or 1.0)                              # orizzontale: robot -> persona
        lat = np.cross([0.0, 0.0, 1.0], f)
        dv = np.asarray(rim) - np.asarray(lip)
        out = {"bordo_labbro_mm": round(float(np.linalg.norm(dv)) * 1000, 1),
               "avanti_mm": round(float(dv @ f) * 1000, 1), "su_mm": round(float(dv[2]) * 1000, 1),
               "lato_mm": round(float(dv @ lat) * 1000, 1)}
        if not boxes:
            return out
        try:
            mj = self.mj
            gl = [g for g in range(self.m.ngeom) if self.m.body_rootid[self.m.geom_bodyid[g]] == self.m.body_rootid[self.target]
                  and self.m.geom_contype[g] | self.m.geom_conaffinity[g]]
            ft = np.zeros(6)
            for nome in ("box_labbro", "box_mento", "box_testa"):
                g2 = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_GEOM, nome)
                if g2 >= 0 and gl:
                    out[nome + "_mm"] = round(min(float(mj.mj_geomDistance(self.m, self.d, g, g2, 0.1, ft))
                                                  for g in gl) * 1000, 1)
        except Exception:
            pass
        return out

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
            self._draw_into(self.renderer.scene)                 # V11.4: anche nel video
            self.ffmpeg.stdin.write(self.renderer.render().tobytes())
            self.n_frames += 1
        if self.viewer is not None and t - getattr(self, "_last_sync", -1.0) >= 1 / 60:
            self._last_sync = t
            self._update_water()
            if getattr(self, "_overlay_dirty", False):
                self.refresh_overlay()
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
        gp_prev, v_max = self.grasp_point().copy(), 0.0          # V11.2: velocità VERA della presa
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
                self.traj.append([round(float(self.d.time), 3), wp["name"]] + [round(float(x), 4) for x in self.q6()])
                gp_now = self.grasp_point()
                v_max = max(v_max, float(np.linalg.norm(gp_now - gp_prev)) / (20 * self.m.opt.timestep))
                gp_prev = gp_now.copy()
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
            blocked = float(np.max(np.abs(self.q6()[:5] - target[:5])))
            if blocked > self.max_grasp_block:            # V11.2: dita sul bordo, braccio "caricato"
                self.report["grasp_blocked"] = {"rad": round(blocked, 3)}
                self.stop()
                return {"ok": False, "error": f"grasp blocked: arm {blocked:.2f} rad short of the grasp pose "
                                              f"(fingers on the rim?), max {self.max_grasp_block} rad"}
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
                                   "rim_to_lip_mm": round(self.rim_to_lip() * 1000, 1),
                                   "bordo_labbro": self.lip_geometry() if wp.get("near_person") else None,   # V11.11
                                   # V11.2: dove è arrivata la presa, velocità massima misurata, distanze (simulate)
                                   "grasp_point_world": [round(float(x), 4) for x in self.grasp_point()],
                                   "v_max_m_s": round(v_max, 4), "duration_s": T,
                                   # V11.2: quanto il braccio è rimasto INDIETRO rispetto al comando (bloccato)
                                   "blocked_rad": round(float(np.max(np.abs(self.q6()[:5] - target[:5]))), 3),
                                   "dist": self.distances() if self.log_distances else None}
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
                              "tip_at_stop": [round(float(x), 4) for x in self.d.xpos[self.gripper_body]]}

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
                                                    "tip_at_stop": [round(float(x), 4) for x in self.d.xpos[self.gripper_body]]}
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

    def reset_home(self) -> None:
        """V11.2 (mappa): rimette tutto come all'avvio (HOME, pinza aperta, scena originale)."""
        from motion.kinematics import HOME
        mj = self.mj
        mj.mj_resetData(self.m, self.d)
        home = list(HOME) + [1.0]
        for a, j, v in zip(self.qadr, self.act, home):
            self.d.qpos[a] = v
            self.d.ctrl[j] = v
        mj.mj_forward(self.m, self.d)
        self.ctrl = np.array(home, float)
        self.holding, self.stopped, self.executed, self.report = False, False, [], {}
        self.settle(0.5)
        self.glass_start = self.glass_center()
        self.free_start = {n: self.d.xpos[b].copy() for n, b in self.free_bodies.items()}

    # ---------------- V11.3: i bicchieri del gemello come quelli VERI (contenuto, colore, livello) ----------------
    LIQUID_RGBA = {"liquido_scuro": (0.24, 0.12, 0.05, 0.95),        # caffè
                   "liquido_trasparente": (0.55, 0.78, 1.0, 0.55),   # acqua
                   "altro_liquido": (0.85, 0.85, 0.80, 0.85)}
    PREFER = {"liquido_scuro": ("bicchiere_succo", "bicchiere_vuoto"),
              "liquido_trasparente": ("bicchiere_succo", "bicchiere_vuoto"),
              "altro_liquido": ("bicchiere_succo", "bicchiere_vuoto"),
              "vuoto": ("bicchiere_vuoto", "bicchiere_succo"),
              "incerto": ("bicchiere_vuoto", "bicchiere_succo")}

    def _cup_geoms(self, body: int):
        """(liquido, guscio) di un bicchiere: geometrie solo grafiche (contype = conaffinity = 0)."""
        mj, m = self.mj, self.m
        liquid, shell = None, []
        for g in range(m.ngeom):
            if m.geom_bodyid[g] != body or m.geom_contype[g] or m.geom_conaffinity[g]:
                continue
            if liquid is None and m.geom_type[g] == mj.mjtGeom.mjGEOM_CYLINDER and 0.02 < m.geom_size[g][0] < 0.029:
                liquid = g
            else:
                shell.append(g)
        return liquid, shell

    def _save_look(self, g: int) -> None:
        if not hasattr(self, "_orig_look"):
            self._orig_look = {}
        if g not in self._orig_look:
            m = self.m
            self._orig_look[g] = (m.geom_rgba[g].copy(), m.geom_size[g].copy(), m.geom_pos[g].copy(), int(m.geom_matid[g]))

    def _restore_looks(self) -> None:
        for g, (rgba, size, pos, mat) in getattr(self, "_orig_look", {}).items():
            self.m.geom_rgba[g], self.m.geom_size[g], self.m.geom_pos[g], self.m.geom_matid[g] = rgba, size, pos, mat

    def _dress_cup(self, body: int, info: dict) -> dict:
        """Solo GRAFICA: colore e altezza del liquido come il bicchiere vero (livello STIMATO da SPILL);
        il bicchiere con liquido scuro diventa blu come quello vero. Massa e collisioni non cambiano."""
        m = self.m
        liquid, shell = self._cup_geoms(body)
        cont = info.get("contenuto", "incerto")
        out = {"contenuto": cont}
        if liquid is not None:
            self._save_look(liquid)
            if cont in self.LIQUID_RGBA and info.get("livello") is not None:
                rgba0, size0, pos0, _ = self._orig_look[liquid]
                bottom = float(pos0[2] - size0[1])
                top = max(bottom + 0.002, min(self.H - 0.003, info["livello"] / 100.0 * self.H))
                half = (top - bottom) / 2
                m.geom_size[liquid][1], m.geom_pos[liquid][2] = half, bottom + half
                m.geom_rgba[liquid] = self.LIQUID_RGBA[cont]
                m.geom_matid[liquid] = -1
                out["liquido_mm"] = round(top * 1000)
            else:
                m.geom_rgba[liquid][3] = 0.0                      # vuoto / incerto: niente liquido
        if cont == "liquido_scuro":                              # il bicchiere vero del caffè è blu
            for g in shell:
                self._save_look(g)
                m.geom_rgba[g] = (0.25, 0.55, 0.95, 0.22)          # V11.3.2: più trasparente: si vede il caffè
                m.geom_matid[g] = -1
            out["bicchiere"] = "blu"
        return out

    def place_cups(self, glass_base, others_base=(), others_info=None) -> dict:
        """V11.1 (gemello digitale): mette i bicchieri della scena DOVE LI VEDE LA CAMERA, prima di pianificare.
        Non è un teletrasporto durante la presa: si fa solo con il braccio in HOME e a mani vuote, poi la fisica
        si assesta. Il bicchiere scelto = target_body; gli altri bicchieri visti = gli altri corpi liberi;
        i corpi liberi in più (non visti dalla camera) vanno sul pavimento, lontano."""
        mj = self.mj
        if self.holding or not self.at_home():
            return {"ok": False, "error": "scene sync refused: arm not at home or holding the glass"}
        b = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, "base")
        R, t = self.d.xmat[b].reshape(3, 3).copy(), self.d.xpos[b].copy()

        def put(body, p_world):
            jt = [j for j in range(self.m.njnt) if self.m.jnt_bodyid[j] == body
                  and self.m.jnt_type[j] == mj.mjtJoint.mjJNT_FREE]
            if not jt:
                return
            a, v = self.m.jnt_qposadr[jt[0]], self.m.jnt_dofadr[jt[0]]
            self.d.qpos[a:a + 3] = p_world
            self.d.qpos[a + 3:a + 7] = [1, 0, 0, 0]
            self.d.qvel[v:v + 6] = 0

        def bottom_world(p_base):          # p_base = centro del bicchiere; l'origine del corpo è sul fondo
            return R @ np.array([p_base[0], p_base[1], p_base[2] - self.H / 2]) + t + np.array([0, 0, 0.001])

        if glass_base is not None:
            put(self.target, bottom_world(glass_base))
        else:                                             # V11.3.1: nessun bicchiere d'acqua sul tavolo vero
            put(self.target, np.array([2.0, -1.8, 0.05]))
        self._restore_looks()
        cups = [bid for n, bid in self.free_bodies.items() if n.startswith("bicchiere") and n != "bicchiere_vino"]
        rest = [bid for n, bid in self.free_bodies.items() if bid not in cups]
        used, dressed = [], []
        if others_info:                                  # V11.3: corpo scelto in base al CONTENUTO visto
            byname = {n: bid for n, bid in self.free_bodies.items()}
            for info in others_info:
                cand = [byname[n] for n in self.PREFER.get(info.get("contenuto"), ()) if n in byname]
                cand += [b for b in cups if b not in cand]
                bid = next((b for b in cand if b in cups and b not in used), None)
                if bid is None:
                    dressed.append({"contenuto": info.get("contenuto"), "nota": "nessun bicchiere libero nella scena"})
                    continue
                put(bid, bottom_world(info["position_m"]))
                used.append(bid)
                d = self._dress_cup(bid, info)
                d["corpo"] = self.mj.mj_id2name(self.m, self.mj.mjtObj.mjOBJ_BODY, bid)
                dressed.append(d)
        else:
            for bid, p in zip(cups, others_base):
                put(bid, bottom_world(p))
                used.append(bid)
        far = [bid for bid in cups + rest if bid not in used]
        for k, bid in enumerate(far):
            put(bid, np.array([2.0, -1.5 + 0.25 * k, 0.05]))
        mj.mj_forward(self.m, self.d)
        self.settle(0.8)
        self.glass_start = self.glass_center()
        self.free_start = {n: self.d.xpos[bid].copy() for n, bid in self.free_bodies.items()}
        gz_base = float((R.T @ (self.glass_center() - t))[2])
        if glass_base is not None and (abs(gz_base - glass_base[2]) > 0.01 or self.glass_tilt_deg() > 5):
            return {"ok": False, "error": f"glass not standing on the simulated table after sync "
                                          f"(z {gz_base:.3f} m, tilt {self.glass_tilt_deg():.0f} deg)"}
        return {"ok": True, "placed": 1 + len(used), "moved_away": len(far), "dressed": dressed,
                "glass_world": [round(float(x), 4) for x in self.glass_center()]}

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


# ---------------- V11.3.2: disegno ArUco SENZA OpenCV (carebot_venv non ha cv2) ----------------
# DICT_4X4_50, ID 0-3, presi da cv2.aruco.generateImageMarker(D, k, 6): 1 = bianco, bordo nero di 1 cella
_ARUCO_4X4 = {
    0: ["000000", "010110", "001010", "000110", "000100", "000000"],
    1: ["000000", "000000", "011110", "010010", "010100", "000000"],
    2: ["000000", "000110", "000110", "000100", "011010", "000000"],
    3: ["000000", "010010", "010010", "001000", "001100", "000000"],
}


def _aruco_image(k: int, cell: int = 16, margin: int = 16):
    """Immagine (lista di righe di byte 0/255) del marker k con il bordo bianco come il foglio stampato."""
    rows = []
    for r in _ARUCO_4X4[k]:
        line = bytes(255 if c == "1" else 0 for c in r for _ in range(cell))
        rows += [line] * cell
    w = len(rows[0]) + 2 * margin
    white = bytes([255]) * w
    rows = [white] * margin + [bytes([255]) * margin + r + bytes([255]) * margin for r in rows] + [white] * margin
    return rows


def _write_png_gray(path: str, rows) -> None:
    """PNG in scala di grigi, solo libreria standard (zlib + struct)."""
    import struct
    import zlib
    h, w = len(rows), len(rows[0])
    raw = b"".join(b"\x00" + r for r in rows)

    def chunk(t, data):
        c = struct.pack(">I", len(data)) + t + data
        return c + struct.pack(">I", zlib.crc32(t + data) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)) \
        + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)

