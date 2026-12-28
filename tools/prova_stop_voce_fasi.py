"""STOP VOCALE in ogni fase del movimento (V11.2) — prova SIMULATA (niente microfono, niente robot).

Per ogni fase scelta: ciclo di bevuta in MuJoCo (tempo reale) con il bicchiere dalla camera FINTA (85%);
quando il braccio entra nella fase, un microfono finto "parla" e un Whisper finto, con il ritardo MISURATO
sul PC (1,3 s con la simulazione attiva, 15 dic), risponde "basta". Il VoiceStop vero (safety/stop_monitor.py,
non modificato) decide lo STOP. Poi: "riprendi" -> "torna a casa" -> "sì" -> deve tornare in HOME.

Misura per ogni fase: ritardo voce->STOP, quanto si muove ancora la pinza, bicchiere ancora in mano,
inclinazione, labbro spinto, ritorno in HOME, bicchiere rimesso sul tavolo.
Questo NON sostituisce la prova con la voce vera (main.py --voice) sul PC.

    python tools/prova_stop_voce_fasi.py --fasi approach_glass,touch_lip,sip1_hold,return_high
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402

from carebot import build, load_config, make_backend, make_kinematics  # noqa: E402
from protocols.messages import Message  # noqa: E402
from safety.stop_monitor import MicStream, StopMonitor, VoiceStop  # noqa: E402

FASI = ["approach_glass", "grasp_glass", "lift_high", "pre_mouth", "approach_lip_3", "touch_lip", "sip1_hold",
        "sip2_tilt", "detach_lip", "leave_mouth", "return_high", "place_glass"]


class FintoMicrofono:
    """Silenzio finché il braccio non entra nella fase scelta, poi voce forte (sempre la stessa finestra)."""
    def __init__(self, backend, fase, plan_names):
        self.be, self.fase, self.names = backend, fase, plan_names
        self.error, self.t_voce = "", None
        self.monitor, self.done = None, False

    def current(self):
        done = len(self.be.executed)
        return self.names[done] if done < len(self.names) else None

    def start(self):
        pass

    def stop(self):
        pass

    def window(self, seconds):
        n = int(MicStream.RATE * seconds)
        if self.done or (self.monitor is not None and self.monitor.triggered is not None):
            self.done = True                             # la persona ha detto "basta" UNA volta, poi tace
            return np.zeros(n, dtype=np.int16)
        if self.t_voce is not None or self.current() == self.fase:
            if self.t_voce is None:
                self.t_voce = time.time()
            return (np.sin(np.arange(n) / 8.0) * 3000).astype(np.int16)
        return np.zeros(n, dtype=np.int16)


class FintoWhisper:
    def __init__(self, delay_s):
        self.delay_s = delay_s

    def quick(self, audio, lang, prompt):
        time.sleep(self.delay_s)
        return {"text": "Basta!", "lang": "it", "no_speech_prob": 0.05, "avg_logprob": -0.25}


def say(bus, text):
    return bus.send(Message("user", "orchestrator", "user_input", {"text": text})).payload


def una_fase(fase, delay_s, cfg):
    from tests.test_v11_1_ciclo_ugreen import Fresh, msg, pieno
    lst = Fresh()
    lst.clock = lambda: lst.latest_rx            # dati della camera sempre freschi (qui si prova la voce)
    lst.feed(msg(pieno(85)))
    be = make_backend("mujoco", False, cfg)
    be.real_time = True
    bus = build(cfg, log=False, say=lambda *a: None, cups_listener=lst, backend=be, kinematics=make_kinematics(cfg))
    r = say(bus, "voglio bere acqua")
    if r.get("status") != "awaiting_confirmation":
        return {"fase": fase, "errore": f"piano: {r}"}
    names = [w["name"] for w in bus.agents["orchestrator"].pending["waypoints"]]
    mic = FintoMicrofono(be, fase, names)
    vs = VoiceStop(FintoWhisper(delay_s), cfg["voice"], stream=mic, verbose=False, log=lambda *a: None)
    mon = StopMonitor(bus.agents["orchestrator"].safety, be, [vs], verbose=False, grace_s=0.0)
    mic.monitor = mon
    bus.agents["execution"].monitor = mon
    r = say(bus, "sì")
    mic.done = True                                       # dopo il "basta" la persona tace
    out = {"fase": fase, "stato_ciclo": r.get("status"), "motivo": r.get("reason", "")}
    trg = mon.triggered
    if trg:
        out["ritardo_voce_stop_s"] = round(trg["wall_t"] - mic.t_voce, 2) if mic.t_voce else None
        out["fermato_al_passo"] = r.get("reason", "").split("at step ")[-1]
        si = getattr(be, "stop_info", {}) or {}
        out.update({k: si.get(k) for k in ("drift_after_stop_mm", "glass_tilt_deg", "glass_in_gripper_mm")})
        out["labbro_spinto_mm"] = round(be.lip_compression() * 1000, 1)
        say(bus, "riprendi")
        r2 = say(bus, "torna a casa")
        r3 = say(bus, "sì") if r2.get("status") == "awaiting_confirmation" else r2
        out["ritorno"] = r3.get("status")
        if r3.get("status") != "done":
            out["ritorno_motivo"] = r3.get("reason") or r2.get("reason")
        out["in_home"] = bool(be.at_home())
        g = be.report.get("glass_back_on_table")
        out["bicchiere_sul_tavolo_mm"] = g["offset_xy_mm"] if g else None
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fasi", default=",".join(FASI))
    ap.add_argument("--ritardo-whisper", type=float, default=1.3)
    ap.add_argument("--out", default="logs/stop_voce_fasi.json")
    a = ap.parse_args()
    cfg = load_config()
    cfg["safety"]["require_confirmation"] = True
    res = []
    for f in a.fasi.split(","):
        t = time.time()
        r = una_fase(f, a.ritardo_whisper, cfg)
        r["secondi_prova"] = round(time.time() - t)
        res.append(r)
        print(json.dumps(r, ensure_ascii=False), flush=True)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    json.dump({"ritardo_whisper_s": a.ritardo_whisper, "risultati": res}, open(a.out, "w"), indent=1, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
