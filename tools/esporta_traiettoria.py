"""Esporta la traiettoria di un ciclo CareBot (V11.2) per Cyberwave. NON manda niente al cloud.

Contenuto (con l'origine di ogni dato dichiarata):
  - piano APPROVATO dal Safety Controller: waypoint, giunti (IK), durate (dopo la velocità adattiva) -> "piano"
  - traiettoria ESEGUITA nel gemello MuJoCo: [t simulato, fase, 6 giunti] ogni 20 passi di fisica -> "simulato"
  - bicchiere: posizione dalla camera (REALE, ArUco), trasformazione tavolo->robot (SIMULATA),
    livello (STIMATO da SPILL)
Uso previsto: la v18 cloud (~/ciclo_ricarica_cloud_v18, con prova_risposta e controlla_coda) riproduce
"esecuzione.giunti" nel twin SO-101 di Cyberwave. Il ponte va scritto sul file vero della v18.
"""
from __future__ import annotations

import json
import time

JOINTS6 = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]


def salva(path: str, bus, backend) -> str:
    orch = bus.agents["orchestrator"]
    plans = [m for m in bus.history if m.intent == "execute"]
    wps = plans[-1].payload["waypoints"] if plans else []
    obj = [m for m in bus.history if m.intent == "object_result" and m.ok]
    cup = obj[-1].payload if obj else {}
    out = {
        "formato": "carebot_traiettoria_v1", "creato": time.strftime("%Y-%m-%d %H:%M:%S"),
        "giunti": JOINTS6, "unita": "radianti (pinza: radianti del modello)",
        "origine_dati": {"posizione_bicchiere": "reale (camera UGREEN + ArUco)" if cup.get("transform") else "scena",
                         "trasformazione_tavolo_robot": (cup.get("transform") or {}).get("tipo", "n/a"),
                         "livello_acqua": cup.get("level_source", "config"),
                         "piano": "IK SO-101 + Safety Controller", "esecuzione": "simulata (MuJoCo locale)"},
        "bicchiere": {k: cup.get(k) for k in ("cup", "position_m", "level_frac")},
        "velocita_adattiva": orch.last_adaptive,
        "piano": [{"nome": w["name"], "durata_s": w.get("duration_s"), "giunti": w.get("joints"),
                   "xyz": w.get("xyz"), "vicino_persona": bool(w.get("near_person")),
                   "fattore_velocita": w.get("speed_factor"), "motivo": w.get("speed_reason")} for w in wps],
        "esecuzione": {"colonne": ["t_s", "fase"] + JOINTS6, "giunti": backend.traj},
        "report": {k: v for k, v in (backend.report or {}).items() if k in ("glass_back_on_table",)},
    }
    with open(path, "w") as f:
        json.dump(out, f, indent=1)
    return f"{path} ({len(wps)} waypoint, {len(backend.traj)} campioni)"
