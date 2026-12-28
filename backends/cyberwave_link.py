"""V11.5: collegamento con il MuJoCo CLOUD di Cyberwave.

Le funzioni di protezione sono quelle della versione STABILE ciclo_ricarica_cloud_v18 (18 dic 2026),
riscritte in una classe (la v18 parte da sola appena importata, quindi non si può importare):
  - manda():           azione 'pose' con i limiti DEL CLOUD (fuori limite -> NON la manda)
  - ricevi():          giunti e posizioni degli oggetti da MQTT (solo source_type 'sim')
  - controlla_coda():  comandi in attesa + braccio fermo da CODA_S s -> CodaCloud (STOP, niente pose rimandate)
  - aspetta_arrivo():  posa persa dal cloud? braccio fermo e lontano -> la rimanda (max 3), poi errore
  - prova_risposta():  valore DIVERSO a ogni prova, 3 prove buone DI FILA (max 8), braccio fermo in HOME 2 s
Le chiamate alla libreria cyberwave sono SOLO quelle già usate dalla v18 (nessuna API inventata).
"""
from __future__ import annotations

import json
import math
import os
import threading
import time

import numpy as np

LO_C = np.radians([-110, -100, -100, -95, -160, -10])      # limiti configurati nel cloud (v18)
HI_C = np.radians([110, 100, 90, 95, 160, 100])
# V11.9: nella scena finale ci sono SOLO i bicchieri del tavolo vero (caffè e vuoto di plastica, creati da
# tools/bicchieri_cyberwave.py); bottiglia/succo/vino non servono più. Obbligatorio: robot + bicchiere d'acqua.
CLOUD_OBJECTS = {"acqua": "bicchiere_acqua", "caffe": "bicchiere_caffe", "vuoto": "bicchiere_vuoto",
                 "bottiglia": "bottiglia_acqua"}
REQUIRED = ("acqua",)


FACCE = ("chiusa", "mezza", "aperta", "sorriso")      # facce della persona (v18): testa_<faccia>_x
FLUSSO_OFF = -0.06                                    # V11.11.1: nascosto 6 cm dentro la testa (la bocca aperta è profonda ~5 cm)


class CodaCloud(RuntimeError):
    pass


class CloudLink:
    def __init__(self, cw, schema, env_name: str = "SO-101 Bere", robot_twin: str = "so101",
                 home6=None, coda_s: float = 4.0, attesa_max_s: float = 12.0, log=print):
        self.cw, self.Schema, self.log = cw, schema, log
        self.api = cw.twins.api
        envs = {e.name: e for e in cw.environments.list()}
        if env_name not in envs:
            raise RuntimeError(f'non trovo l\'ambiente Cyberwave "{env_name}"')
        self.env = str(envs[env_name].uuid)
        T = {t.name: t for t in cw.twins.list() if str(t.environment_uuid) == self.env}
        manca = [n for n in [robot_twin] + [CLOUD_OBJECTS[k] for k in REQUIRED] if n not in T]
        if manca:
            raise RuntimeError(f'in "{env_name}" mancano i twin {manca}')
        self.rob = T[robot_twin]
        self.obj = {k: T[n] for k, n in CLOUD_OBJECTS.items() if n in T}      # i facoltativi solo se ci sono
        self.missing = [n for k, n in CLOUD_OBJECTS.items() if n not in T]
        self.flusso = T.get("flusso_acqua")               # getto d'acqua vicino al bicchiere: si sposta con lui
        # V11.10: bocca della persona e acqua del bicchiere, COME LA v18: azione nel cloud + SPECCHIO MQTT per l'editor
        # (l'editor disegna i giunti dei twin non-robot solo se arrivano via mqtt.update_joints_state)
        self.pers = T.get("persona_occhiali")
        act = lambda t: {a.get("joint") for a in ((cw.twins.get_raw(str(t.uuid)).to_dict().get("universal_schema") or {})
                                                  .get("actuators") or [])} if t is not None else set()
        self.facce_ok = all(f"testa_{f}_x" in act(self.pers) for f in FACCE)
        mot = act(T.get("bicchiere_acqua"))
        self.n_dischi = max([k + 1 for k in range(40) if f"acqua_{k}" in mot] or [0])
        # V11.11: flusso bordo -> bocca SOLO GRAFICO: twin facoltativo "flusso_bocca" (motore flusso_bocca_x:
        # 0 = visibile sul labbro, FLUSSO_OFF = nascosto dentro la testa). Senza il twin: tutto il resto va lo stesso.
        self.flusso_b = T.get("flusso_bocca")
        self.flusso_b_ok = "flusso_bocca_x" in act(self.flusso_b)
        self._specchio = {}                               # uuid -> giunti da rimandare all'editor
        self._specchio_on = False
        self.scene_pos = {k: self._twin_pos(t) for k, t in self.obj.items()}      # V11.7: posizioni nella SCENA
        self.scene_pos0 = {k: list(v) for k, v in self.scene_pos.items()}         # quelle trovate all'avvio
        self.flusso_pos = None if self.flusso is None else self._twin_pos(self.flusso)
        raw = cw.twins.get_raw(str(self.rob.uuid)).to_dict()
        us = raw.get("universal_schema") or {}
        self.GJ = sorted([j.get("name") for j in us.get("joints", []) if str(j.get("type", "")).lower() == "revolute"],
                         key=lambda n: int("".join(c for c in n if c.isdigit()) or 0))
        if len(self.GJ) != 6:
            raise RuntimeError(f"giunti del SO-101 nel cloud inattesi: {self.GJ}")
        js = raw.get("joint_states") or {}
        js = js.get("positions", js) if isinstance(js, dict) else {}
        self.twin_joints = [float(js.get(g, 99)) for g in self.GJ]
        self.HOME = np.asarray(home6, float)
        self.CODA_S = coda_s
        # V11.9.1 (registro 28 dic 16:31): il cloud ESEGUE IN RITARDO (1,1 / 1,2 / 1,6 / 4,0 / 4,4 s, anche in HOME) e poi
        # va verso il comando GIUSTO. Coda vera (17 dic) = il braccio va verso comandi VECCHI. Quindi: oltre CODA_S si
        # ASPETTA senza mandare altro, fino a ATTESA_MAX_S; STOP se si muove verso un'altra posa o se il ritardo è troppo
        self.ATTESA_MAX_S = attesa_max_s
        self.RITARDI = []                     # (fase, secondi) dei ritardi del cloud oltre CODA_S
        self._attesa = None                   # (fase, t inizio, distanza dal comando all'inizio)
        # stato da MQTT
        self.lk = threading.Lock()
        self.stato, self.REG, self.INVIATI = {}, [], []
        self.CONTA = [0]
        self.MOTO, self.MOTO_RIF, self.IN_ATTESA, self.CODA = [time.time()], [None], [None], [False]
        self.ULTIMO_Q = [None]
        self.RIMANDATE = 0
        self.sim = None

    # ---------- V11.7: posizione dei twin nella SCENA (editor) — gratis, provato il 27 dic ----------
    def _twin_pos(self, t):
        r = self.cw.twins.get_raw(str(t.uuid)).to_dict()
        return [float(r.get("position_x") or 0.0), float(r.get("position_y") or 0.0), float(r.get("position_z") or 0.0)]

    def sposta_twin(self, k: str, x: float, y: float, z: float | None = None) -> list:
        """sposta un oggetto della scena (x, y; z solo se data) e rilegge la posizione"""
        t = self.obj[k]
        kw = {"position_x": float(x), "position_y": float(y)}
        if z is not None:
            kw["position_z"] = float(z)
        self.cw.twins.update(str(t.uuid), **kw)
        p = self._twin_pos(t)
        if abs(p[0] - x) > 1e-4 or abs(p[1] - y) > 1e-4:
            raise RuntimeError(f"{t.name}: posizione non aggiornata (letto {p})")
        if k == "acqua" and self.flusso is not None and self.flusso_pos is not None:
            dx, dy = x - self.scene_pos["acqua"][0], y - self.scene_pos["acqua"][1]
            fx, fy = self.flusso_pos[0] + dx, self.flusso_pos[1] + dy
            self.cw.twins.update(str(self.flusso.uuid), position_x=fx, position_y=fy)
            self.flusso_pos = [fx, fy, self.flusso_pos[2]]
        self.scene_pos[k] = p
        self.INVIATI.append({"t": round(time.time(), 3), "fase": "scena", "twin": t.name, "xy": [round(x, 4), round(y, 4)]})
        return p

    # ---------- controllo gratis (nessuna simulazione accesa) ----------
    def home_error_rad(self) -> float:
        return max(abs(a - h) for a, h in zip(self.twin_joints[:5], self.HOME[:5]))

    # ---------- MQTT (come v18) ----------
    def ricevi(self, topic, data=None):
        if data is None:
            topic, data = "?", topic
        try:
            x = data if isinstance(data, dict) else json.loads(data)
        except Exception:
            return
        if x.get("source_type") not in (None, "sim"):
            return
        with self.lk:
            self.CONTA[0] += 1
            t_ = round(time.time(), 3)
            if str(self.rob.uuid) in topic and isinstance(x.get("positions"), dict):
                self.stato.setdefault("robot", {}).update(x["positions"])
                self.REG.append({"t": t_, "robot": {k: float(v) for k, v in x["positions"].items()}})
                ora_ = {g: float(self.stato["robot"][g]) for g in self.GJ[:5] if g in self.stato["robot"]}
                rif = self.MOTO_RIF[0]
                if rif is None or max((abs(ora_[g] - rif.get(g, ora_[g])) for g in ora_), default=0.0) > 0.004:
                    if rif is not None:
                        self.MOTO[0] = time.time()
                        self.IN_ATTESA[0] = None
                    self.MOTO_RIF[0] = ora_
            for k, tw in self.obj.items():
                if str(tw.uuid) in topic:
                    if isinstance(x.get("position"), dict):
                        self.stato[k] = x["position"]
                        self.REG.append({"t": t_, k: {a: float(x["position"][a]) for a in "xyz"}})
                    if isinstance(x.get("rotation"), dict):
                        self.stato[k + "_rot"] = x["rotation"]

    def pos(self, k):
        with self.lk:
            p = self.stato.get(k)
        return None if p is None else np.array([float(p["x"]), float(p["y"]), float(p["z"])])

    def incl(self, k="acqua"):
        with self.lk:
            r = self.stato.get(k + "_rot")
        if not r or not all(a in r for a in "wxyz"):
            return None
        w, x, y, z = (float(r[a]) for a in "wxyz")
        n = w * w + x * x + y * y + z * z
        return math.degrees(math.acos(max(-1.0, min(1.0, 1 - 2 * (x * x + y * y) / n))))

    def centro(self, k, h):
        """centro dell'oggetto = origine (sul fondo) + asse * h"""
        p = self.pos(k)
        with self.lk:
            r = self.stato.get(k + "_rot")
        if p is None or not r or not all(a in r for a in "wxyz"):
            return p
        w, x, y, z = (float(r[a]) for a in "wxyz")
        n = math.sqrt(w * w + x * x + y * y + z * z)
        w, x, y, z = w / n, x / n, y / n, z / n
        return p + h * np.array([2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)])

    def letti(self):
        with self.lk:
            q = dict(self.stato.get("robot", {}))
        return np.array([float(q[g]) for g in self.GJ]) if all(g in q for g in self.GJ) else None

    # ---------- comandi (come v18) ----------
    def manda(self, q, ms, nome):
        q = np.asarray(q, float)
        if np.any(q < LO_C - 1e-4) or np.any(q > HI_C + 1e-4):
            raise RuntimeError(f'posa fuori dai limiti del cloud in "{nome}": {np.round(np.degrees(q), 1).tolist()} (NON la mando)')
        req = self.Schema(action_type="pose", joints={g: float(v) for g, v in zip(self.GJ, q)},
                          environment_uuid=self.env, source_type="sim", transition_ms=int(ms), hold_ms=0)
        self.api.src_app_api_twins_execute_twin_action(self.rob.uuid, req)
        self.INVIATI.append({"t": round(time.time(), 3), "fase": nome, "q": [round(float(v), 5) for v in q], "ms": int(ms)})
        prev = self.ULTIMO_Q[0]
        if self.IN_ATTESA[0] is None or (prev is not None and self.arrivato(prev, 0.05)):
            self.IN_ATTESA[0] = time.time()      # V11.9.1: il comando precedente era arrivato: si conta da ORA
        self.ULTIMO_Q[0] = q

    # ---------- V11.10: bocca e acqua (v18) ----------
    def _azione_twin(self, tw, valori: dict, ms: int, nome: str):
        req = self.Schema(action_type="pose", joints={n: float(v) for n, v in valori.items()},
                          environment_uuid=self.env, source_type="sim", transition_ms=int(ms), hold_ms=0)
        self.api.src_app_api_twins_execute_twin_action(tw.uuid, req)
        self.INVIATI.append({"t": round(time.time(), 3), "fase": nome, "giunti": valori, "ms": int(ms)})
        with self.lk:
            self._specchio[str(tw.uuid)] = dict(valori)
        try:
            self.cw.mqtt.update_joints_state(tw.uuid, {n: float(v) for n, v in valori.items()})   # l'editor subito
        except Exception:
            pass

    def faccia(self, f: str, ms: int = 300) -> bool:
        if not self.facce_ok or self.sim is None:
            return False
        try:
            self._azione_twin(self.pers, {f"testa_{g}_x": (0.0 if g == f else -0.02) for g in FACCE}, ms, "faccia " + f)
            return True
        except Exception as e:
            self.log(f"      (bocca: {type(e).__name__}: {str(e)[:120]})")
            return False

    def flusso_bocca(self, on: bool, ms: int = 200) -> bool:
        """V11.11: SOLO GRAFICA (non è una simulazione dei fluidi): velo d'acqua dal bordo al labbro"""
        if not self.flusso_b_ok or self.sim is None:
            return False
        try:
            self._azione_twin(self.flusso_b, {"flusso_bocca_x": 0.0 if on else FLUSSO_OFF}, ms,
                              "flusso bocca " + ("acceso" if on else "spento"))
            return True
        except Exception as e:
            self.log(f"      (flusso: {type(e).__name__}: {str(e)[:120]})")
            return False

    def livelli_acqua(self, frac: float) -> dict:
        """v18 livelli_b: con 15 dischi sottili a 0 ml TUTTI scendono nel fondo; con 5 resta un disco in fondo"""
        n = self.n_dischi
        h = max(0.0, min(1.0, frac)) * n
        if n >= 15:
            return {f"acqua_{k}": -0.004 * min(k + 1, max(0.0, k + 1 - h)) for k in range(n)}
        return {f"acqua_{k}": (-0.0122 * min(k, max(0.0, k + 1 - h)) if k else 0.0) for k in range(n)}

    def acqua(self, frac: float, ms: int = 400) -> bool:
        if self.n_dischi < 5 or self.sim is None:
            return False
        try:
            self._azione_twin(self.obj["acqua"], self.livelli_acqua(frac), ms, f"acqua del cloud al {frac * 100:.0f}%")
            return True
        except Exception as e:
            self.log(f"      (acqua: {type(e).__name__}: {str(e)[:120]})")
            return False

    def _specchio_loop(self):
        """come la v18: rimanda all'editor gli ultimi giunti di bocca e acqua (1 volta al secondo)"""
        while self._specchio_on:
            with self.lk:
                items = list(self._specchio.items())
            for u, v in items:
                try:
                    self.cw.mqtt.update_joints_state(u, v)
                except Exception:
                    pass
            time.sleep(1.0)

    def azione_oggetto(self, k, valori: dict, ms: int, nome: str):
        req = self.Schema(action_type="pose", joints={n: float(v) for n, v in valori.items()},
                          environment_uuid=self.env, source_type="sim", transition_ms=int(ms), hold_ms=0)
        self.api.src_app_api_twins_execute_twin_action(self.obj[k].uuid, req)
        self.INVIATI.append({"t": round(time.time(), 3), "fase": nome, "giunti": valori, "ms": int(ms)})

    def controlla_coda(self, nome):
        a, q = self.letti(), self.ULTIMO_Q[0]
        if a is None or q is None:
            return
        dist = float(np.abs(a[:5] - np.asarray(q)[:5]).max())
        if dist <= 0.05:
            self.IN_ATTESA[0] = None
            self._fine_attesa()
            return
        ora = time.time()
        if self._attesa is not None:
            fase, t_in, d_in = self._attesa
            if dist > d_in + 0.03:                                    # si muove, ma NON verso il comando attuale
                self.CODA[0] = True
                raise CodaCloud(f"il braccio del cloud va verso un'altra posa (comandi vecchi in coda?) durante "
                                f"\"{nome}\": scarto da {np.degrees(d_in):.0f} a {np.degrees(dist):.0f} gradi")
            if ora - self.MOTO[0] < 0.5:                              # ripartito verso il comando giusto
                self._fine_attesa()
                return
        if self.IN_ATTESA[0] is not None and ora - self.IN_ATTESA[0] > self.CODA_S and ora - self.MOTO[0] > self.CODA_S:
            if self._attesa is None:
                self._attesa = (nome, max(self.MOTO[0], self.IN_ATTESA[0]), dist)
                self.log(f"      [cloud] il cloud è in RITARDO durante \"{nome}\" (fermo da {ora - self.MOTO[0]:.1f} s): "
                         f"aspetto senza mandare altri comandi (max {self.ATTESA_MAX_S:.0f} s)")
            fermo_da = ora - max(self.MOTO[0], self.IN_ATTESA[0])           # da quando c'è un comando che non parte
            if fermo_da > self.ATTESA_MAX_S:
                self.CODA[0] = True
                raise CodaCloud(f"il cloud NON esegue i comandi: braccio fermo da {fermo_da:.1f} s "
                                f"(max {self.ATTESA_MAX_S:.0f} s) durante \"{nome}\". Riprova piu tardi.")

    def _fine_attesa(self):
        if self._attesa is not None:
            fase, t_in, _ = self._attesa
            dt = round(time.time() - t_in, 1)
            self.RITARDI.append((fase, dt))
            self.log(f"      [cloud] ripartito verso il comando giusto dopo {dt} s di ritardo")
            self._attesa = None

    def arrivato(self, q, tol=0.10):
        a = self.letti()
        return a is not None and float(np.abs(a[:5] - np.asarray(q)[:5]).max()) < tol

    def fermo(self, dt=1.0):
        a = self.letti()
        time.sleep(dt)
        b = self.letti()
        return a is not None and b is not None and float(np.abs(a[:5] - b[:5]).max()) < 0.004

    def aspetta_arrivo(self, q, nome, timeout=20.0, tol=0.10):
        t_ = time.time()
        timeout = max(timeout, self.ATTESA_MAX_S + 8.0)        # V11.9.1: c'è posto per un ritardo misurato del cloud
        n_ = 0
        while not self.arrivato(q, tol) and n_ < 3 and time.time() - t_ < timeout:
            time.sleep(0.5)
            self.controlla_coda(nome)
            # V11.9.1: niente pose rimandate mentre il cloud è in ritardo (si allungherebbe la coda); al massimo UNA
            # dopo metà dell'attesa massima, come la ripartenza vista il 28 dic in approach_lip_3
            if self._attesa is not None and (n_ >= 1 or time.time() - self._attesa[1] < self.ATTESA_MAX_S / 2):
                continue
            if not self.arrivato(q, tol) and time.time() - t_ > 2.0 and self.fermo(0.8):
                self.controlla_coda(nome)
                n_ += 1
                self.RIMANDATE += 1
                a = self.letti()
                self.log(f"      [cloud] braccio fermo a {np.degrees(np.abs(a[:5] - np.asarray(q)[:5]).max()):.0f} gradi "
                         f"dalla posa: la rimando ({n_}/3)")
                self.manda(q, 1500, "rimandata: " + nome)
                time.sleep(1.6)
        while not self.arrivato(q, tol):
            self.controlla_coda(nome)
            if time.time() - t_ > timeout:
                a = self.letti()
                e = "nessun angolo" if a is None else f"{np.degrees(np.abs(a[:5] - np.asarray(q)[:5]).max()):.0f} gradi"
                raise RuntimeError(f'il braccio del cloud non arriva alla fine di "{nome}" in {timeout:.0f} s (scarto {e})')
            time.sleep(0.05)
        self._fine_attesa()
        return time.time() - t_

    def prova_risposta(self):
        buone, ult, HOME = 0, None, self.HOME
        for n in range(1, 9):
            v = 0.08 + 0.025 * (n - 1)                      # mai due valori uguali
            q = HOME.copy()
            q[4] = v
            t_ = time.time()
            self.manda(q, 500, f"prova di risposta {n}")
            while time.time() - t_ < 6 and not (self.letti() is not None and abs(self.letti()[4] - v) < 0.012):
                time.sleep(0.02)
            dt = time.time() - t_
            arrivata = self.letti() is not None and abs(self.letti()[4] - v) < 0.012
            self.manda(HOME, 500, f"prova di risposta {n} (ritorno)")
            t2 = time.time()
            while not self.arrivato(HOME, 0.02) and time.time() - t2 < 4:
                time.sleep(0.02)
            time.sleep(0.5)
            a0 = self.letti()
            time.sleep(2.0)
            a1 = self.letti()
            quieto = a0 is not None and a1 is not None and self.arrivato(HOME, 0.03) and float(np.abs(a1[:5] - a0[:5]).max()) < 0.01
            ok = arrivata and dt < 1.5 and quieto
            buone = buone + 1 if ok else 0
            ult = dt
            self.log(f"[cloud] prova di risposta {n}/8: " + (f"{dt:.1f} s" if arrivata else "NON arrivata in 6 s")
                     + ("" if quieto else ", il braccio si muove DA SOLO (coda)") + (f"  OK {buone}/3" if ok else "  -> NON buona"))
            if buone >= 3:
                self.IN_ATTESA[0] = None
                self.MOTO[0] = time.time()
                return ult
            if not ok:
                time.sleep(8)
        raise RuntimeError("il cloud non risponde in modo affidabile (servono 3 prove buone di fila): "
                           "mi fermo PRIMA di toccare il bicchiere. Riprova piu' tardi.")

    # ---------- avvio / arresto della simulazione (A PAGAMENTO) ----------
    def avvia(self, durata_s: int):
        cw = self.cw
        for _ in range(10):                                  # niente simulazioni vecchie accese (v18)
            a = cw.environments.simulations.get_active(self.env)
            if not a:
                break
            self.log("[cloud] simulazione VECCHIA ancora accesa: la fermo ...")
            try:
                a.stop()
            except Exception:
                pass
            time.sleep(5)
        else:
            raise RuntimeError("non riesco a fermare la simulazione vecchia: fermala a mano in Cyberwave")
        self.log(f"[cloud] avvio MuJoCo nel cloud (max {durata_s} s) ...")
        self.sim = cw.environments.simulations.start(self.env, backend="mujoco", duration=int(durata_s))
        self.sim.wait_until_active(timeout=300)      # 28 dic: 150 s non bastavano
        self.log(f"[cloud] MuJoCo ATTIVO ({getattr(self.sim, 'status', '?')})")
        cw.affect("playground", environment_id=self.env)
        for prova in range(1, 4):
            if not cw.mqtt.connected:
                cw.mqtt.connect()
            for _ in range(40):
                if cw.mqtt.connected:
                    break
                time.sleep(0.25)
            for u in [self.rob.uuid] + [t.uuid for t in self.obj.values()]:
                cw.mqtt.subscribe(f"cyberwave/joint/{u}/+", self.ricevi)
                cw.mqtt.subscribe(f"cyberwave/twin/{u}/#", self.ricevi)
            self.manda(self.HOME, 1000, "HOME (sveglia)")
            t_ = time.time()
            while time.time() - t_ < 40 and (self.letti() is None or self.pos("acqua") is None):
                time.sleep(1)
            if self.letti() is not None and self.pos("acqua") is not None:
                if not self._specchio_on:
                    self._specchio_on = True
                    threading.Thread(target=self._specchio_loop, daemon=True).start()
                return
            self.log(f"[cloud] MQTT tentativo {prova}/3: robot {'si' if self.letti() is not None else 'no'}, "
                     f"bicchiere {'si' if self.pos('acqua') is not None else 'no'} (messaggi {self.CONTA[0]})")
            try:
                cw.mqtt.disconnect()
            except Exception:
                pass
            time.sleep(2)
        raise RuntimeError("non ricevo robot e bicchiere da MQTT dopo 3 tentativi")

    def ferma(self):
        self._specchio_on = False
        if self.sim is None:
            return "nessuna simulazione accesa"
        try:
            self.sim.stop()
            self.sim = None
            return "MuJoCo cloud FERMATO"
        except Exception as e:
            return f"!!! non riesco a fermare MuJoCo cloud: {e} -> FERMALO A MANO in Cyberwave"

    def salva_registro(self, extra: dict) -> str:
        H = os.path.expanduser("~")
        d = f"{H}/Scaricati" if os.path.isdir(f"{H}/Scaricati") else H
        f = os.path.join(d, time.strftime("registro_carebot_cloud_%Y%m%d_%H%M%S.json"))
        with self.lk:
            json.dump({"giunti": self.GJ, "inviati": self.INVIATI, "campioni": list(self.REG), **extra},
                      open(f, "w"), default=str)
        return f
