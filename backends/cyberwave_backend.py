"""V11.11 (28 dic): realismo della bevuta NEL CLOUD, senza toccare Safety Controller, limiti dei giunti e piano approvato:
  - labbro del cloud: la persona del gemello locale viene messa sul labbro inferiore VERO del cloud (punta del labbro
    della v18, misurata nel cloud a dicembre: 13 mm più in alto del punto locale) e il piano mira lì;
  - a ogni passo vicino alla bocca: bordo del bicchiere DEL CLOUD rispetto al labbro del cloud (avanti / su / lato, mm);
    a 8 cm dalla bocca: se il bordo del cloud entrerebbe nel labbro più di 3 mm (come la v18) -> NON si avvicina;
  - bocca della persona = facce del piano, mandate all'INIZIO del passo (si apre mentre il bicchiere si avvicina,
    labbra sul bordo durante i sorsi, chiusa quando si allontana);
  - acqua del cloud che scende PIANO durante l'attesa del sorso (stessa quantità del gemello);
  - flusso bordo -> bocca SOLO GRAFICO (twin facoltativo "flusso_bocca"): acceso nel sorso, spento quando il
    bicchiere si raddrizza o allo STOP. Non è una simulazione dei fluidi.

V11.5: il braccio del MuJoCo CLOUD di Cyberwave esegue il piano di CareBot.

CareBot resta il cervello: voce, camera, scelta del bicchiere, sorsi, IK, Safety Controller (NON modificato).
Il piano APPROVATO va a due esecutori, passo per passo:
  1. il gemello MuJoCo locale (stesso mondo "SO-101 Bere": base a (0.244, -0.092, 0.72), -60 gradi), che controlla
     fisica, labbra, urti, come sempre;
  2. il SO-101 del cloud, con le protezioni della v18 (limiti del cloud, prova di risposta, guardiano della coda,
     pose perse rimandate, MuJoCo cloud fermato SUBITO se in coda).
Il backend si chiama ancora "mujoco": anche il cloud è una SIMULAZIONE MuJoCo (R17: trasformazione simulata ammessa
solo in simulazione). Nessun robot vero.

Controlli PRIMA di muovere il cloud (se uno fallisce: niente movimento e MuJoCo cloud fermato):
  - SO-101 del cloud in HOME;
  - bicchiere d'acqua del cloud entro 20 mm dal bicchiere del piano (quello visto dalla camera);
  - succo, vino e bottiglia del cloud messi nel gemello locale -> controllo urti del piano con quegli oggetti;
  - prova di risposta della v18 (3 buone di fila).
Controlli DURANTE (STOP se falliscono):
  - prima di chiudere la pinza: bicchiere del cloud fra le dita (entro 8 mm);
  - dopo il sollevamento: il bicchiere del cloud è salito (presa vera);
  - con il bicchiere in mano: non è scivolato/caduto (entro 30 mm dalla presa);
  - davanti alla bocca (8 cm): bicchiere del cloud entro 12 mm da dove lo prevede CareBot, se no non si avvicina.
"""
from __future__ import annotations

import copy
import json
import time
from pathlib import Path

import numpy as np

from backends.cyberwave_link import CodaCloud
from backends.mujoco_backend import JOINTS6, MuJoCoBackend

HOLD_STEPS_FROM = "grasp_glass"
CLOUD_NAMES = {"acqua": "bicchiere_acqua", "caffe": "bicchiere_caffe", "vuoto": "bicchiere_vuoto"}
HOLD_STEPS_TO = "release_glass"
# V11.11.1 (28 dic, mesh vera della persona del cloud, tools/labbro_mesh_cloud.py): profilo del viso "mezza" ->
# labbro inferiore davanti a x 0.4946-0.4975 per z 1.006-1.018, APERTURA della bocca a z 1.020-1.026, labbro superiore
# da z 1.030. Il punto della v18 (z 1.018) è il BORDO ALTO del labbro inferiore, subito sotto l'apertura: CONFERMATO.
# (la mesh di collisione coll_labbro arriva a z 1.0126: il bordo del bicchiere a 1.016 resta sopra, non la spinge.)
# V11.11: punta del labbro inferiore della persona NEL CLOUD (mondo), dalla v18 (comandi_ricarica.json "labbro",
# usata nei cicli cloud di dicembre con bordo-labbro 2-4 mm). Il punto "labbro" del gemello locale è
# (0.4950, 0.0000, 1.0046): quello del cloud è 1.6 mm più avanti e 13.4 mm più in ALTO.
# tools/verifica_labbro_cloud.py (gratis) lo rilegge dal cloud e lo salva in ~/BACKUP_CYBERWAVE/labbro_cloud.json.
LABBRO_CLOUD_V18 = (0.4965542507532735, 0.0, 1.018)
FILE_LABBRO = Path.home() / "BACKUP_CYBERWAVE" / "labbro_cloud.json"
MAX_DENTRO_LABBRO_MM = 3.0          # come la v18: verso il viso al massimo 3 mm oltre il punto del labbro


def labbro_cloud(cc: dict):
    """(punto, fonte): config > file della verifica > v18"""
    if cc.get("labbro_cloud_m"):
        return [float(x) for x in cc["labbro_cloud_m"]], "config cyberwave.labbro_cloud_m"
    try:
        j = json.loads(FILE_LABBRO.read_text())
        if j.get("labbro_cloud_m"):
            return [float(x) for x in j["labbro_cloud_m"]], f"{FILE_LABBRO.name} ({j.get('fonte', '?')})"
    except Exception:
        pass
    return list(LABBRO_CLOUD_V18), "v18 (misurato nel cloud a dicembre)"


class CyberwaveBackend(MuJoCoBackend):
    def __init__(self, *a, link=None, pay: bool = False, glass_tol_m: float = 0.020, mouth_tol_m: float = 0.012,
                 grasp_tol_m: float = 0.008, max_cloud_s: int = 900, log=print, **kw):
        kw["real_time"] = True                       # il gemello locale va al passo del cloud
        super().__init__(*a, **kw)
        self.link, self.pay, self.log = link, pay, log
        self.glass_tol, self.mouth_tol, self.grasp_tol = glass_tol_m, mouth_tol_m, grasp_tol_m
        self.max_cloud_s = max_cloud_s
        self.label = "MuJoCo CLOUD Cyberwave + gemello locale (simulazione, nessun robot)"
        self.cloud_on = False
        self.cloud_holding = False
        self.cloud_report = {"passi": {}, "controlli": []}
        self._scratch = self.mj.MjData(self.m)
        self.lip_cloud = None                         # V11.11: labbro del cloud (mondo)
        self._plan = []
        self.flow_on = False

    # ---------------- utilità ----------------
    def _q_cloud(self, wp) -> np.ndarray:
        return np.array([float(wp["joints"][j]) for j in JOINTS6])

    def _grasp_point_at(self, q6) -> np.ndarray:
        """punto di presa del gemello locale con i giunti LETTI dal cloud (stesso robot, stesso mondo)"""
        d = self._scratch
        d.qpos[:] = self.d.qpos
        for k, j in enumerate(self.arm_qadr):
            d.qpos[j] = q6[k]
        self.mj.mj_kinematics(self.m, d)
        R = d.xmat[self.gripper_body].reshape(3, 3)
        return d.xpos[self.gripper_body] + R @ self.g_held

    @property
    def arm_qadr(self):
        if not hasattr(self, "_arm_qadr"):
            self._arm_qadr = [self.m.jnt_qposadr[self.mj.mj_name2id(self.m, self.mj.mjtObj.mjOBJ_JOINT, j)] for j in JOINTS6]
        return self._arm_qadr

    def _set_body(self, name: str, p_world) -> bool:
        b = self.mj.mj_name2id(self.m, self.mj.mjtObj.mjOBJ_BODY, name)
        if b < 0:
            return False
        jt = [j for j in range(self.m.njnt) if self.m.jnt_bodyid[j] == b and self.m.jnt_type[j] == self.mj.mjtJoint.mjJNT_FREE]
        if not jt:
            return False
        a, v = self.m.jnt_qposadr[jt[0]], self.m.jnt_dofadr[jt[0]]
        self.d.qpos[a:a + 3] = p_world
        self.d.qpos[a + 3:a + 7] = [1, 0, 0, 0]
        self.d.qvel[v:v + 6] = 0
        return True

    def _check(self, nome, ok, **dati):
        self.cloud_report["controlli"].append({"controllo": nome, "ok": bool(ok), **dati})
        self.log(f"[cloud] controllo {nome}: {'OK' if ok else 'NON OK'} {dati}")
        return ok

    # ---------------- prima di muovere ----------------
    def before_execute(self, waypoints: list[dict]) -> tuple[bool, str]:
        self._plan = list(waypoints)                  # V11.11: per prevedere il contatto col labbro
        if self.link is None:
            return False, "Cyberwave non collegato (vedi il messaggio all'avvio)"
        if not self.pay:
            return False, ("SOLO CONTROLLO (gratis): per eseguire nel cloud Cyberwave (A PAGAMENTO) riavvia CareBot "
                           "con --accetto-costo")
        if self.cloud_on:
            return True, ""                           # es. ritorno sicuro dopo uno STOP: la simulazione è già accesa
        try:
            err_home = self.link.home_error_rad()
            if not self._check("SO-101 del cloud in HOME", err_home < 0.08, scarto_gradi=round(float(np.degrees(err_home)), 1)):
                return False, "SO-101 nel cloud NON in HOME: prima  ~/cwml_venv/bin/python ~/home_so101_v1/home_so101.py --esegui"
            durata = min(self.max_cloud_s, int(sum(float(w.get("duration_s") or 1.0) for w in waypoints) * 1.5 + 300))
            self.link.avvia(durata)
            self.cloud_on = True
            time.sleep(2.0)
            P0 = {k: self.link.pos(k) for k in self.link.obj}
            self.cloud_report["oggetti_cloud_inizio"] = {k: None if p is None else [round(float(x), 4) for x in p] for k, p in P0.items()}
            # 1) il bicchiere del cloud è dove il piano lo aspetta? (origine dei corpi = fondo, in entrambi)
            local = self.d.xpos[self.target].copy()
            d_xy = float(np.linalg.norm(P0["acqua"][:2] - local[:2]))
            if not self._check("bicchiere del cloud = bicchiere del piano", d_xy <= self.glass_tol,
                               distanza_mm=round(d_xy * 1000, 1), cloud=np.round(P0["acqua"], 3).tolist(),
                               piano=np.round(local, 3).tolist()):
                raise RuntimeError(f"il bicchiere d'acqua nel cloud è a {d_xy * 1000:.0f} mm da quello del piano "
                                   f"(max {self.glass_tol * 1000:.0f} mm): sposta il bicchiere VERO nel punto del tavolo "
                                   f"indicato all'avvio")
            self.cloud_z0 = float(P0["acqua"][2])
            # 2) gli altri oggetti del cloud nel gemello locale -> urti del piano con QUEGLI oggetti
            # V11.9: caffè -> corpo "bicchiere_succo" del gemello, vuoto -> "bicchiere_vuoto"; ciò che non c'è nel
            # cloud va lontano anche nel gemello (così il controllo urti vede gli STESSI oggetti)
            far = iter([[-2.0, 1.5, 0.05], [-2.0, 2.0, 0.05], [-2.0, 2.5, 0.05], [-2.0, 3.0, 0.05]])
            for k, body in (("caffe", "bicchiere_succo"), ("vuoto", "bicchiere_vuoto"), ("bottiglia", "bottiglia")):
                if P0.get(k) is not None:
                    self._set_body(body, P0[k])
                elif k not in self.link.obj:
                    self._set_body(body, next(far))
                else:                                # twin fisso: niente MQTT -> posizione della scena
                    self._set_body(body, self.link.scene_pos[k])
            self._set_body("bicchiere_vino", next(far))             # il calice del gemello non è usato: lontano
            self.mj.mj_forward(self.m, self.d)
            self._mark_start()
            hits = self.check_collisions(waypoints)
            if not self._check("piano senza urti con gli oggetti del cloud", not hits, urti=hits[:3]):
                raise RuntimeError(f"con gli oggetti del cloud il piano urterebbe: {hits[0]}")
            # 3) livello dell'acqua del cloud = livello stimato dalla camera (solo grafica del cloud)
            self._cloud_water()
            # 4) il cloud risponde davvero (v18)
            self.link.prova_risposta()
            return True, ""
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}"
            self.log(f"[cloud] STOP prima di muovere: {msg}")
            self._shutdown(f"controllo fallito: {msg}")
            return False, f"Cyberwave: {exc}"

    # ---------------- V11.7: bicchieri della camera -> scena Cyberwave ----------------
    CLOUD_FROM_LOCAL = (("acqua", None), ("caffe", "bicchiere_succo"), ("vuoto", "bicchiere_vuoto"))

    # V11.7.1: la bottiglia non c'è sul tavolo vero -> parcheggiata sul pavimento, lontana da tutto (ripristino: tools/)
    BOTTLE_PARK = (-0.80, -1.00, 0.0)

    def sync_cloud_scene(self, min_move_m: float = 0.005, min_gap_m: float = 0.06) -> str:
        """Chiamata dal gemello in diretta SOLO nelle condizioni sicure (HOME, pinza vuota, calibrazione valida, dati
        recenti) e SOLO a simulazione cloud spenta: sposta i twin della scena dove la camera vede i bicchieri.
        Mappa (V11.9): acqua -> bicchiere_acqua, scuro -> bicchiere_caffe, vuoto -> bicchiere_vuoto.
        Un bicchiere che la camera non vede torna alla posizione iniziale della scena."""
        if self.link is None:
            return "cloud non collegato"
        if self.cloud_on:
            return "simulazione cloud accesa: scena NON modificata"
        targets = {}
        for k, body in self.CLOUD_FROM_LOCAL:
            if k not in self.link.obj:
                continue                                         # twin non presente nella scena: niente da spostare
            b = self.target if body is None else self.mj.mj_name2id(self.m, self.mj.mjtObj.mjOBJ_BODY, body)
            p = self.d.xpos[b] if b >= 0 else None
            in_use = p is not None and abs(p[0]) < 1.5 and abs(p[1]) < 1.5 and abs(p[2] - 0.72) < 0.06
            targets[k] = (float(p[0]), float(p[1]), "camera") if in_use else (*self.link.scene_pos0[k][:2], "posto iniziale")
        pts = list(targets.items())
        for i in range(len(pts)):
            for j in range(i + 1, len(pts)):
                d = float(np.hypot(pts[i][1][0] - pts[j][1][0], pts[i][1][1] - pts[j][1][1]))
                if d < min_gap_m:
                    return (f"scena NON aggiornata: {pts[i][0]} e {pts[j][0]} sarebbero a {d * 100:.1f} cm "
                            f"(min {min_gap_m * 100:.0f} cm)")
        moved = []
        bott = self.link.scene_pos.get("bottiglia") if "bottiglia" in self.link.obj else None
        if bott is not None and np.hypot(bott[0] - self.BOTTLE_PARK[0], bott[1] - self.BOTTLE_PARK[1]) > min_move_m:
            self.link.sposta_twin("bottiglia", self.BOTTLE_PARK[0], self.BOTTLE_PARK[1], z=self.BOTTLE_PARK[2])
            moved.append("bottiglia_acqua -> pavimento (non c'è sul tavolo vero)")
        for k, (x, y, why) in targets.items():
            cur = self.link.scene_pos[k]
            if np.hypot(cur[0] - x, cur[1] - y) > min_move_m:
                self.link.sposta_twin(k, x, y)
                moved.append(f"{CLOUD_NAMES[k]} -> ({x:.3f}, {y:.3f}) [{why}]")
        return ("scena Cyberwave aggiornata: " + "; ".join(moved)) if moved else ""

    # ---------------- V11.11: persona del gemello = persona del cloud ----------------
    def align_person(self, lip_world, fonte: str = "", max_shift_m: float = 0.03):
        """sposta la persona del gemello locale (viso, labbro, testa insieme) perché il suo punto 'labbro' coincida
        con il labbro del cloud. Ritorna il labbro nel sistema della BASE (per il piano) o None."""
        mj = self.mj
        pb = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, "persona")
        if pb < 0 or self.lip_sid < 0 or self.base_body < 0:
            self.log("[cloud] persona o labbro non trovati nel gemello: labbro NON allineato")
            return None
        mj.mj_forward(self.m, self.d)
        lip0 = self.d.site_xpos[self.lip_sid].copy()
        delta = np.asarray(lip_world, float) - lip0
        if np.linalg.norm(delta) > max_shift_m:
            self.log(f"[cloud] labbro del cloud a {np.linalg.norm(delta) * 1000:.0f} mm da quello locale (max "
                     f"{max_shift_m * 1000:.0f}): NON allineo, controlla con tools/verifica_labbro_cloud.py")
            return None
        self.m.body_pos[pb] += delta
        mj.mj_forward(self.m, self.d)
        self.lip_cloud = self.d.site_xpos[self.lip_sid].copy()
        R = self.d.xmat[self.base_body].reshape(3, 3)
        mouth_base = [round(float(v), 4) for v in R.T @ (self.lip_cloud - self.d.xpos[self.base_body])]
        self.cloud_report["labbro_cloud"] = {"mondo": [round(float(v), 4) for v in self.lip_cloud], "fonte": fonte,
                                             "spostamento_persona_mm": [round(float(v) * 1000, 1) for v in delta],
                                             "bocca_base_m": mouth_base}
        self.log(f"[cloud] labbro inferiore del cloud ({fonte}): persona del gemello spostata di "
                 f"{', '.join(f'{v * 1000:+.1f}' for v in delta)} mm (x, y, z); il piano mira lì")
        return mouth_base

    def match_cloud_glass(self, r_cloud: float) -> dict:
        """V12.2: il bicchiere d'acqua del GEMELLO ha la misura del bicchiere VERO del cloud (r 25 mm, 15 dischi),
        come la persona allineata al labbro del cloud. Prima il gemello aveva r 30 mm: le dita aperte scendendo si
        appoggiavano sul suo bordo (run 28 dic 22:24 e 22:33: braccio locale fermo 0,13 / 0,27 rad), mentre nel cloud
        il bicchiere passava. Cambia SOLO il raggio delle collisioni cilindriche di quel bicchiere nel gemello:
        robot, piano, Safety Controller, soglie e cloud restano uguali."""
        mj = self.mj
        out = {"raggio_prima_m": [], "raggio_dopo_m": r_cloud, "mesh_non_cambiate": 0}
        for g in range(self.m.ngeom):
            if self.m.geom_bodyid[g] != self.target:
                continue
            if self.m.geom_type[g] == mj.mjtGeom.mjGEOM_CYLINDER and (self.m.geom_contype[g] or self.m.geom_conaffinity[g]):
                out["raggio_prima_m"].append(round(float(self.m.geom_size[g][0]), 4))
                self.m.geom_size[g][0] = r_cloud
                self.m.geom_rbound[g] = float(np.hypot(r_cloud, self.m.geom_size[g][1]))
            elif self.m.geom_type[g] == mj.mjtGeom.mjGEOM_MESH and (self.m.geom_contype[g] or self.m.geom_conaffinity[g]):
                out["mesh_non_cambiate"] += 1
        if out["raggio_prima_m"]:
            self.R_glass = r_cloud                     # bordo usato nei controlli bordo-labbro del gemello
            mj.mj_forward(self.m, self.d)
        self.cloud_report["bicchiere_gemello"] = out
        self.log(f"[cloud] bicchiere d'acqua del gemello come quello del cloud: raggio {out['raggio_prima_m']} -> "
                 f"{r_cloud * 1000:.0f} mm" + (f" (ATTENZIONE: {out['mesh_non_cambiate']} collisioni mesh NON cambiate)"
                                               if out["mesh_non_cambiate"] else ""))
        return out

    def _r_cloud(self) -> float:
        """raggio del bicchiere d'acqua del cloud: config, altrimenti 15 dischi = bicchiere da 50 mm della v18, se no 60 mm"""
        if getattr(self, "R_cloud", None):
            return self.R_cloud
        return 0.025 if getattr(self.link, "n_dischi", 0) >= 15 else 0.030

    def _rim_cloud(self):
        """punto del bordo del bicchiere DEL CLOUD verso il labbro (posizione e rotazione lette via MQTT)"""
        if self.lip_cloud is None:
            return None
        top = self.link.centro("acqua", self.H)               # origine sul fondo + asse * altezza = centro del bordo
        bot = self.link.pos("acqua")
        if top is None or bot is None:
            return None
        ax = (top - bot) / (np.linalg.norm(top - bot) or 1.0)
        to = self.lip_cloud - top
        to[2] = 0.0
        n = to - (to @ ax) * ax
        n /= (np.linalg.norm(n) or 1.0)
        return top + self._r_cloud() * n

    def _rim_planned(self, wp):
        """bordo voluto dal piano (sistema MONDO) per un passo di bevuta: xyz (centro) + asse, nella base"""
        if not wp.get("xyz") or not wp.get("axis"):
            return None
        R = self.d.xmat[self.base_body].reshape(3, 3)
        c = R @ np.asarray(wp["xyz"], float) + self.d.xpos[self.base_body]
        v = R @ np.asarray(wp["axis"], float)
        to = self.lip_cloud - c if self.lip_cloud is not None else self.d.site_xpos[self.lip_sid] - c
        to[2] = 0.0
        n = to - (to @ v) * v
        n /= (np.linalg.norm(n) or 1.0)
        return c + v * self.H / 2 + self._r_cloud() * n           # stesso bicchiere del cloud: l'errore resta solo del braccio

    def _mark_start(self):
        """dopo aver spostato gli oggetti: si appoggiano, poi nuovo riferimento per 'urto inatteso' del gemello"""
        self.settle(0.8)
        self.glass_start = self.glass_center()
        self.free_start = {n: self.d.xpos[b].copy() for n, b in self.free_bodies.items()}

    def _cloud_water(self):
        """livello dell'acqua del cloud = livello del gemello (stimato dalla camera), con lo specchio per l'editor"""
        frac = self.water.level / max(1e-6, self.water.rim)
        if self.link.acqua(frac, 800):
            self.cloud_report["acqua_cloud_pct"] = round(frac * 100)
            self.log(f"[cloud] acqua del cloud al {frac * 100:.0f}% (stimato dalla camera), {self.link.n_dischi} dischi")
        else:
            self.log(f"[cloud] acqua del cloud NON impostata (dischi con motore: {self.link.n_dischi})")
        self.log(f"[cloud] bocca della persona: {'comandata' if self.link.facce_ok else 'NON comandabile (niente motori testa_*_x)'}")
        self.log("[cloud] flusso bordo->bocca: " + ("twin flusso_bocca pronto (SOLO GRAFICA)" if self.link.flusso_b_ok
                                                     else "NON disponibile (manca il twin flusso_bocca con il motore "
                                                          "flusso_bocca_x): il resto va lo stesso"))
        self.link.faccia("chiusa", 300)
        self.link.flusso_bocca(False, 100)

    def _inizio_passo(self, wp: dict, ms: int):
        """V11.11: PRIMA di muovere: bocca del piano (si apre mentre il bicchiere arriva), acqua che scende durante
        l'attesa del sorso (stessa quantità del gemello), flusso grafico acceso/spento"""
        name = wp["name"]
        if wp.get("face"):
            self.link.faccia(wp["face"], min(ms, 900))
        elif name == "home":
            self.link.faccia("sorriso", 600)
        if name.startswith("sip") and name.endswith("_back") or name in ("detach_lip", "leave_lip"):
            self._flusso(False, "bicchiere raddrizzato")
        if wp.get("sip") and wp.get("hold_s"):
            w = copy.deepcopy(self.water)
            f0 = w.level / max(1e-6, w.rim)
            ml = w.drink(self.glass_tilt_deg(), wp["sip"])          # come farà il gemello in questo passo
            f1 = w.level / max(1e-6, w.rim)
            if f1 < f0 - 1e-4:
                self._flusso(True, f"sorso {wp['sip']}: {ml:.1f} ml")
                self.link.acqua(f1, ms)                            # il cloud interpola: scende per tutta l'attesa
            self.cloud_report.setdefault("acqua_sorsi", []).append(
                {"sorso": wp["sip"], "da_pct": round(f0 * 100, 1), "a_pct": round(f1 * 100, 1), "ml": round(float(ml), 1),
                 "inclinazione_gradi": round(self.glass_tilt_deg(), 1), "fonte": "modello del gemello (STIMATO)"})

    def _flusso(self, on: bool, perche: str):
        if on == self.flow_on:
            return
        if self.link.flusso_bocca(on, 150 if not on else 250):
            self.flow_on = on
            self.cloud_report.setdefault("flusso_grafico", []).append({"t": round(time.time(), 2), "acceso": on,
                                                                        "perche": perche})

    def _misura_labbro(self, name: str, wp: dict, info: dict):
        """V11.11: bordo del bicchiere del CLOUD rispetto al labbro del cloud; davanti alla bocca prevede il contatto"""
        if not wp.get("near_person"):
            return
        rim = self._rim_cloud()
        if rim is None:
            return
        g = self.lip_geometry(rim=rim, lip=self.lip_cloud, boxes=False)
        g_loc = self.lip_geometry(boxes=False)                    # gemello locale (= il previsto)
        info["bordo_labbro_cloud"] = g
        info["bordo_labbro_gemello"] = g_loc
        if name == "near_mouth":
            # bordo VOLUTO al contatto (touch_lip) + errore del cloud misurato qui = dove arriverà nel cloud
            tp = next((w for w in self._plan if w["name"] == "touch_lip"), None)
            rim_loc = self._rim_planned(wp)
            if tp is not None and rim_loc is not None:
                err = rim - rim_loc
                pred = self.lip_geometry(rim=self._rim_planned(tp) + err, lip=self.lip_cloud, boxes=False)
                info["contatto_previsto_cloud"] = pred
                ok = pred["avanti_mm"] <= MAX_DENTRO_LABBRO_MM
                if not self._check("bordo del cloud sul labbro senza entrare (previsto al contatto)", ok,
                                   previsto=pred, errore_cloud_mm=[round(float(v) * 1000, 1) for v in err]):
                    raise RuntimeError(f"nel cloud il bordo entrerebbe nel labbro di {pred['avanti_mm']:.1f} mm "
                                       f"(max {MAX_DENTRO_LABBRO_MM:.0f}): non mi avvicino alla bocca")
                self.log(f"[cloud] contatto previsto: bordo {pred['avanti_mm']:+.1f} mm avanti, {pred['su_mm']:+.1f} mm su, "
                         f"{pred['lato_mm']:+.1f} mm di lato rispetto al labbro del cloud")
        elif name in ("touch_lip",) or (name.startswith("sip") and name.endswith("_hold")):
            self.log(f"[cloud] {name}: bordo-labbro {g['bordo_labbro_mm']:.1f} mm (avanti {g['avanti_mm']:+.1f}, "
                     f"su {g['su_mm']:+.1f}, lato {g['lato_mm']:+.1f}) | gemello {g_loc['bordo_labbro_mm']:.1f} mm, "
                     f"labbro spinto {self.lip_compression() * 1000:.1f} mm")

    # ---------------- un passo ----------------
    def run_step(self, wp: dict) -> dict:
        if not self.cloud_on:
            return super().run_step(wp)               # controllo gratis / nessun cloud: solo il gemello locale
        name = wp["name"]
        try:
            q = self._q_cloud(wp)
            ms = max(250, int(float(wp.get("duration_s") or 1.0) * 1000))
            self.link.controlla_coda(name)
            self._inizio_passo(wp, ms)                    # V11.11: bocca, acqua, flusso (solo grafica)
            self.link.manda(q, ms, name)
            res = super().run_step(wp)                # il gemello locale, allo stesso passo (real_time)
            if not res.get("ok"):
                self._hold_cloud(f"locale: {res.get('error')}")
                return res
            tol = 0.018 if name == "descend_glass" else 0.06
            w = self.link.aspetta_arrivo(q, name, timeout=max(20.0, ms / 1000 + 10), tol=tol)
            a = self.link.letti()
            err = float(np.degrees(np.abs(a[:5] - q[:5]).max())) if a is not None else None
            info = {"attesa_s": round(w, 2), "scarto_giunti_gradi": None if err is None else round(err, 1)}
            gc = self.link.centro("acqua", self.H / 2)
            if gc is not None and a is not None:
                gp = self._grasp_point_at(a)
                rel_cloud = gc - gp                                   # bicchiere rispetto alla pinza, nel cloud
                rel_local = self.glass_center() - self.grasp_point()  # lo stesso nel gemello locale (= il previsto)
                info["bicchiere_cloud"] = [round(float(x), 4) for x in gc]
                info["bicchiere_presa_mm"] = round(float(np.linalg.norm(rel_cloud)) * 1000, 1)
                info["diverso_dal_previsto_mm"] = round(float(np.linalg.norm(rel_cloud - rel_local)) * 1000, 1)
                info["inclinato_gradi"] = None if self.link.incl() is None else round(self.link.incl(), 1)
            self.cloud_report["passi"][name] = info
            self._gates(name, wp, info, gc)
            self._misura_labbro(name, wp, info)           # V11.11
            if name == "home":
                self._shutdown("ciclo finito in HOME")
            return {"ok": True}
        except CodaCloud as exc:
            self._shutdown(f"cloud in coda: {exc}", subito=True)
            return {"ok": False, "error": f"Cyberwave in coda: {exc}"}
        except Exception as exc:
            self._hold_cloud(f"{type(exc).__name__}: {exc}")
            return {"ok": False, "error": f"Cyberwave: {exc}"}

    def _gates(self, name, wp, info, gc):
        if name == "descend_glass" and gc is not None:
            d = info["diverso_dal_previsto_mm"] / 1000
            if not self._check("bicchiere fra le dita prima di chiudere (come nel gemello)", d <= self.grasp_tol,
                               diverso_dal_previsto_mm=round(d * 1000, 1)):
                raise RuntimeError(f"nel cloud il bicchiere è a {d * 1000:.0f} mm da dove dovrebbe essere fra le dita: NON chiudo")
        if name == HOLD_STEPS_FROM:
            self.cloud_holding = True
        if name == "lift_glass":
            z = None if gc is None else float(self.link.pos("acqua")[2])
            ok = z is not None and z >= self.cloud_z0 + 0.04
            if not self._check("presa vera nel cloud (bicchiere sollevato)", ok,
                               salito_mm=None if z is None else round((z - self.cloud_z0) * 1000, 1)):
                raise RuntimeError("presa fallita nel cloud: il bicchiere non è salito")
        if self.cloud_holding and name not in (HOLD_STEPS_FROM, HOLD_STEPS_TO) and gc is not None:
            if info["diverso_dal_previsto_mm"] > 30:
                raise RuntimeError(f"nel cloud il bicchiere è scivolato/caduto ({info['diverso_dal_previsto_mm']:.0f} mm "
                                   f"più in là che nel gemello)")
        if name == "near_mouth" and gc is not None:
            d = float(np.linalg.norm(gc - self.glass_center()))
            if not self._check("bicchiere davanti alla bocca come previsto", d <= self.mouth_tol, distanza_mm=round(d * 1000, 1)):
                raise RuntimeError(f"nel cloud il bicchiere è a {d * 1000:.0f} mm da dove lo prevede CareBot: "
                                   f"non mi avvicino alla bocca")
        if name == HOLD_STEPS_TO:
            self.cloud_holding = False
            p = self.link.pos("acqua")
            if p is not None and self.cloud_report.get("oggetti_cloud_inizio", {}).get("acqua"):
                p0 = np.array(self.cloud_report["oggetti_cloud_inizio"]["acqua"])
                self.cloud_report["bicchiere_rimesso_cloud_mm"] = round(float(np.linalg.norm(p[:2] - p0[:2])) * 1000, 1)

    # ---------------- stop / fine ----------------
    def _hold_cloud(self, why: str):
        self.cloud_report.setdefault("stop", []).append(why)
        try:                                              # V11.11: STOP -> flusso spento, acqua ferma dov'è ora
            if self.link is not None and self.cloud_on:
                self._flusso(False, "STOP")
                f = round(self.water.level / max(1e-6, self.water.rim), 4)
                if getattr(self, "_acqua_stop", None) != f:        # una volta sola per lo stesso livello
                    self.link.acqua(f, 150)
                    self._acqua_stop = f
        except Exception:
            pass
        try:
            a = self.link.letti() if self.link is not None else None
            if a is not None and self.cloud_on:
                self.link.manda(a, 300, "STOP: tengo la posizione")
        except Exception:
            pass

    def stop(self) -> None:
        super().stop()
        if self.cloud_on:
            self._hold_cloud("STOP")

    def _shutdown(self, why: str, subito: bool = False):
        if self.link is None:
            return
        self.cloud_report["fine"] = why
        try:
            if self.cloud_on:
                self._flusso(False, "fine")
        except Exception:
            pass
        self.cloud_report["ritardi_cloud_s"] = list(getattr(self.link, "RITARDI", []))
        if self.cloud_on or self.link.sim is not None:
            self.log(f"[cloud] {self.link.ferma()}" + (" (SUBITO: niente comandi in più nella coda)" if subito else ""))
        self.cloud_on = False
        try:
            f = self.link.salva_registro({"carebot": self.cloud_report})
            self.log(f"[cloud] registro salvato: {f}")
        except Exception as e:
            self.log(f"[cloud] (registro: {e})")

    def close(self) -> str:
        if self.cloud_on:
            self._shutdown("CareBot chiuso")
        return super().close()
