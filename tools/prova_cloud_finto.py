"""V11.5: prova GRATIS di CareBot -> Cyberwave con un cloud FINTO (nessuna rete, nessun credito).

Il cloud finto imita quello che il collegamento usa davvero (stesse chiamate della v18): ambiente, twin, giunti,
azioni 'pose' eseguite DOPO una latenza e interpolate, MQTT a 10 Hz. Gli oggetti del cloud finto sono quelli del
gemello locale (così la prova controlla il collegamento, non la fisica del cloud).

    python tools/prova_cloud_finto.py veloce      # cloud che risponde in 0,2 s: ciclo completo
    python tools/prova_cloud_finto.py coda30      # cloud in coda 30 s: STOP prima di toccare il bicchiere
    python tools/prova_cloud_finto.py rallenta    # veloce all'inizio, poi in coda: STOP durante il movimento
    python tools/prova_cloud_finto.py spostato    # bicchiere del cloud 35 mm più in là: rifiuto prima di muovere
"""
from __future__ import annotations

import collections
import copy
import os
import sys
import threading
import time
from types import SimpleNamespace as NS

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _Raw:
    def __init__(self, d):
        self.d = d

    def to_dict(self):
        return self.d


class FakeCloud:
    GJ = ["_1", "_2", "_3", "_4", "_5", "_6"]

    def __init__(self, home6, latency=0.2, later=None, glass_offset=(0.0, 0.0), objects=None, ritardi=None):
        self.home = np.array(home6, float)
        self.lat, self.later, self.goff = latency, later, np.array(glass_offset)
        self.ritardi = ritardi
        self.objects = objects                              # callable -> {k: (pos, quat_wxyz)}
        self.queue = collections.deque()
        self.cur = self.home.copy()
        self.subs = []
        self.alive = False
        tw = lambda n: NS(name=n, uuid=f"uuid-{n}", environment_uuid="env-1")
        self._twins = [tw(n) for n in ("so101", "bicchiere_acqua", "bicchiere_caffe", "bicchiere_vuoto",
                                       "persona_occhiali", "flusso_acqua", "flusso_bocca")]   # V11.11
        me = self
        self.environments = NS(list=lambda: [NS(name="SO-101 Bere", uuid="env-1")],
                               simulations=NS(get_active=lambda env: None, start=lambda env, backend, duration: me._start(duration)))
        self.scene = {"uuid-bicchiere_acqua": {"position_x": -0.016, "position_y": -0.242, "position_z": 0.72},
                      "uuid-bicchiere_caffe": {"position_x": 0.072, "position_y": -0.338, "position_z": 0.72},
                      "uuid-bicchiere_vuoto": {"position_x": -0.1, "position_y": -0.3, "position_z": 0.72},
                      "uuid-flusso_acqua": {"position_x": -0.006, "position_y": -0.241, "position_z": 0.705}}
        self.n_updates = 0
        self.twins = NS(list=lambda: self._twins, get_raw=self._raw, update=self._update,
                        api=NS(src_app_api_twins_execute_twin_action=self._action))
        self.mqtt = NS(connected=False, connect=self._connect, subscribe=lambda topic, cb: self.subs.append((topic, cb)),
                       disconnect=lambda: None, update_joints_state=lambda *a, **k: None)
        self.affect = lambda *a, **k: None
        self.n_actions = 0

    def _update(self, uuid, **kw):                       # V11.7: posizioni della scena (come cw.twins.update)
        d = self.scene.setdefault(uuid, {"position_x": 0.0, "position_y": 0.0, "position_z": 0.72})
        d.update({k: float(v) for k, v in kw.items() if k.startswith("position_")})
        self.n_updates += 1

    def _raw(self, uuid):
        if uuid == "uuid-so101":
            return _Raw({"universal_schema": {"joints": [{"name": g, "type": "revolute"} for g in self.GJ]},
                         "joint_states": {"positions": dict(zip(self.GJ, self.home.tolist()))}})
        if uuid == "uuid-bicchiere_acqua":
            return _Raw({"universal_schema": {"actuators": [{"joint": f"acqua_{k}"} for k in range(15)]},
                         **self.scene.get(uuid, {})})
        if uuid == "uuid-flusso_bocca":                                       # V11.11: flusso grafico
            return _Raw({"universal_schema": {"actuators": [{"joint": "flusso_bocca_x"}]}})
        if uuid == "uuid-persona_occhiali":
            return _Raw({"universal_schema": {"actuators": [{"joint": f"testa_{f}_x"} for f in
                                                            ("chiusa", "mezza", "aperta", "sorriso")]}})
        return _Raw({"universal_schema": {}, **self.scene.get(uuid, {})})

    def _connect(self):
        self.mqtt.connected = True

    def _action(self, uuid, req):
        self.n_actions += 1
        if uuid != "uuid-so101":
            return
        lat = self.lat if self.later is None or time.time() < self.later[0] else self.later[1]
        if self.ritardi:                                          # ritardi misurati nel cloud il 28 dic
            lat = self.ritardi[self.n_actions % len(self.ritardi)]
        q = np.array([req.joints[g] for g in self.GJ])
        self.queue.append((time.time() + lat, q, max(0.05, req.transition_ms / 1000)))

    def _start(self, duration):
        self.alive = True
        self.t_end = time.time() + duration
        threading.Thread(target=self._loop, daemon=True).start()
        me = self
        return NS(wait_until_active=lambda timeout: None, status="active", stop=lambda: setattr(me, "alive", False))

    def _loop(self):
        seg, tick = None, 0
        while self.alive and time.time() < self.t_end:
            now = time.time()
            if seg is None and self.queue and self.queue[0][0] <= now:
                _, q, T = self.queue.popleft()
                seg = (now, self.cur.copy(), q, T)
            if seg is not None:
                s = min(1.0, (now - seg[0]) / seg[3])
                s = s * s * (3 - 2 * s)
                self.cur = seg[1] + (seg[2] - seg[1]) * s
                if now - seg[0] >= seg[3]:
                    seg = None
            if tick % 5 == 0:
                for topic, cb in list(self.subs):
                    if "uuid-so101" in topic and "/joint/" in topic:
                        cb(topic.replace("+", "x"), {"source_type": "sim", "positions": dict(zip(self.GJ, self.cur.tolist()))})
                objs = self.objects() if self.objects else {}
                for k, (p, qw) in objs.items():
                    p = np.array(p, float) + (np.r_[self.goff, 0.0] if k == "bicchiere_acqua" else 0.0)
                    for topic, cb in list(self.subs):
                        if f"uuid-{k}/" in topic and "/twin/" in topic:
                            cb(topic.replace("#", "pose"), {"source_type": "sim", "position": dict(zip("xyz", p.tolist())),
                                                            "rotation": dict(zip("wxyz", list(map(float, qw))))})
            tick += 1
            time.sleep(0.02)


class _Schema:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def main(caso: str) -> int:
    from carebot import build, load_config, make_backend, make_kinematics
    from backends.cyberwave_link import CloudLink
    from motion.kinematics import HOME
    from protocols.messages import Message
    from vision.cups_udp import CupsUDPListener
    from vision.finto_ugreen import BASE

    cfg = load_config()
    holder = {}
    EN = os.environ.get("PROVA_LANG") == "en"          # V12: tutto in inglese (frasi della persona e terminale)
    if EN:
        import i18n
        i18n.set_lang("en")

    def objects():
        be = holder.get("be")
        if be is None:
            return {}
        out = {}
        for k, body in (("bicchiere_acqua", be.target_name), ("bicchiere_caffe", "bicchiere_succo"),
                        ("bicchiere_vuoto", "bicchiere_vuoto")):
            b = be.mj.mj_name2id(be.m, be.mj.mjtObj.mjOBJ_BODY, body)
            if b >= 0:
                out[k] = (be.d.xpos[b].copy(), be.d.xquat[b].copy())
        return out

    kw = dict(veloce=dict(latency=0.2), stopsorso=dict(latency=0.2), coda30=dict(latency=30.0), spostato=dict(latency=0.2, glass_offset=(0.035, 0.0)),
              ritardo=dict(ritardi=[0.2, 0.2, 0.2, 1.2, 0.2, 1.6, 0.2, 4.4, 0.2, 6.0, 0.2]))
    fc = FakeCloud(list(HOME) + [1.0], objects=objects, **kw.get(caso, {}))
    if caso == "rallenta":
        fc.later = (time.time() + 75.0, 30.0)
    link = CloudLink(fc, _Schema, home6=list(HOME) + [1.0], log=print)
    cfg["_cloud_pay"], cfg["_cloud_link"] = True, link
    cfg.setdefault("cyberwave", {})["raggio_bicchiere_cloud_m"] = float(os.environ.get("PROVA_R", "0.025"))   # V12.2: gemello = cloud (25 mm)
    if os.environ.get("PROVA_VECCHIO"):
        cfg["cyberwave"]["gemello_bicchiere_come_cloud"] = False
    lst = CupsUDPListener(clock=lambda: 0.0)
    cups = copy.deepcopy(BASE)
    X, Y = (float(v) for v in os.environ.get("PROVA_XY", "7.8,9.9").split(","))   # default: bicchiere del cloud (v18)
    cups[2].update(X_cm=X, Y_cm=Y, livello=90)
    cups[0].update(X_cm=1.0, Y_cm=23.5)
    cups[1].update(X_cm=34.0, Y_cm=23.5)
    for c in cups:
        c["visto_da_s"] = 10.0
    lst.feed({"tipo_messaggio": "carebot_bicchieri", "versione": 3, "t": 0, "fotogramma": 1,
              "calibrazione": {"stato": "ok", "marker_visti": [0, 1, 2, 3], "valida_per_movimento": True,
                               "camera_spostata": False, "misure_cm": [35.0, 24.0]}, "bicchieri": cups})
    be = make_backend("cyberwave", False, cfg)
    holder["be"] = be
    bus = build(cfg, log=False, say=(print if EN else (lambda *a: None)), cups_listener=lst, backend=be, kinematics=make_kinematics(cfg))
    t0 = time.time()
    if caso == "stopsorso":                      # V11.11: STOP mentre il flusso è acceso (attesa del 1o sorso)
        import threading

        def _guarda():
            while not any(e["fase"] == "flusso bocca acceso" for e in link.INVIATI):
                time.sleep(0.05)
            time.sleep(0.5)
            if EN:                                       # V12: STOP VOCALE in inglese, come lo sente VoiceStop
                from safety.stop_monitor import VoiceStop
                mon = bus.agents["execution"].monitor
                print("[stopsorso] >>> the person says: 'Stop!'")
                ok = VoiceStop.check_text(NS(heard=[]), "Stop!", mon)
                print(f"[stopsorso] VoiceStop.check_text('Stop!') -> STOP {'GIVEN' if ok else 'NOT given'}")
            else:
                print("[stopsorso] >>> STOP durante il sorso")
                be.stop()
        threading.Thread(target=_guarda, daemon=True).start()
    if caso == "stopsorso":
        from safety.stop_monitor import StopMonitor
        bus.agents["execution"].monitor = StopMonitor(bus.agents["orchestrator"].safety, be, [])
    r1 = bus.send(Message("user", "orchestrator", "user_input",
                          {"text": "I would like some water" if EN else "voglio bere acqua",
                           **({"lang": "en"} if EN else {})})).payload
    print(f"[{caso}] piano: {r1.get('status')} {r1.get('reason') or ''} sorsi {r1.get('sips_deg')}")
    if r1.get("status") != "awaiting_confirmation":
        return 1
    r2 = bus.send(Message("user", "orchestrator", "user_input", {"text": "yes" if EN else "sì", **({"lang": "en"} if EN else {})}))
    p = r2.payload
    print(f"\n[{caso}] ESITO: {p.get('status')} | {p.get('reason') or ''} | sorsi {p.get('sips')} | "
          f"{time.time() - t0:.0f} s | azioni al cloud {fc.n_actions} | cloud acceso alla fine: {fc.alive}")
    if caso == "stopsorso" and EN:                    # V12: resume + go home + yes, in inglese
        for frase in ("resume", "go home", "yes"):
            r = bus.send(Message("user", "orchestrator", "user_input", {"text": frase, "lang": "en"}))
            print(f"[stopsorso] person: '{frase}' -> {r.payload.get('status')} {r.payload.get('task', '')} "
                  f"{r.payload.get('reason') or ''}")
            time.sleep(0.5)
    rep = be.cloud_report
    print(f"[{caso}] controlli: " + "; ".join(f"{c['controllo']}={'OK' if c['ok'] else 'NO'}" for c in rep["controlli"]))
    print(f"[{caso}] bicchiere rimesso nel cloud: {rep.get('bicchiere_rimesso_cloud_mm')} mm | fine: {rep.get('fine')}")
    print(f"[{caso}] ritardi del cloud aspettati: {rep.get('ritardi_cloud_s')}")
    print(f"[{caso}] bocca e acqua mandate: " + ", ".join(e["fase"] for e in link.INVIATI
                                                     if e["fase"].startswith(("faccia", "acqua", "flusso"))))
    be.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "veloce"))
