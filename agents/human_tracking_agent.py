"""Human Tracking Agent.

Fonti della posizione della bocca (sempre nel sistema della BASE del robot):
  - "config"  (V1/V2): valore simulato dal file di configurazione;
  - scena MuJoCo (V3, --sim): punto "labbro" della persona simulata;
  - "webcam"  (V4, --webcam): la TUA bocca, misurata da mouth_tracking_v1 (MediaPipe)
    e ricevuta via UDP.

Regole V4 (webcam), tutte devono essere vere, altrimenti il compito si ferma:
  - misura arrivata da meno di max_age_s (il tracker sta girando);
  - almeno min_valid_streak misure VALIDE di fila (~0.5 s di misura stabile);
  - affidabilità >= min_reliability.
Se mouth_tracking_v1 è calibrato con ArUco usa "bocca_robot_m" (calibrated=True);
altrimenti trasforma "bocca_camera_m" con una posa PROVVISORIA della webcam
(calibrated=False): va bene solo per il dry-run, l'Orchestrator la rifiuta con un robot.
"""
from __future__ import annotations

import time

from agents.base import BaseAgent
from protocols.messages import Message


def apply_T(T, p):
    return [round(sum(T[i][j] * p[j] for j in range(3)) + T[i][3], 4) for i in range(3)]


class HumanTrackingAgent(BaseAgent):
    name = "human_tracking"
    title = "Human Tracking Agent"

    def __init__(self, scene: dict, client=None, mouth_listener=None, tracking_cfg: dict | None = None,
                 sleep=time.sleep, **kw):
        super().__init__(**kw)
        self.scene = scene
        self.client = client
        self.listener = mouth_listener
        self.cfg = tracking_cfg or {}
        self.sleep = sleep

    def tracking_status(self) -> tuple[bool, str]:
        """Controllo ISTANTANEO (senza attesa), usato dal Safety Controller prima di ogni passo
        vicino alla persona (R7). Scena/config: valori fissi, sempre validi."""
        if self.listener is None:
            return True, ""
        c = self.cfg
        m, age, streak = self.listener.state()
        if m is None or age > c.get("max_age_s", 1.0):
            return False, "no fresh mouth data"
        if not m.get("valida", False):
            return False, f"mouth measurement invalid ({m.get('stato', '?')})"
        if m.get("affidabilita", 0.0) < c.get("min_reliability", 0.7):
            return False, f"reliability {m.get('affidabilita', 0):.2f} too low"
        return True, ""

    def mouth_status(self) -> tuple[bool, str]:
        """R13: la bocca è aperta? Webcam: misura di mouth_tracking_v1. Simulazione: la faccia
        simulata viene aperta dal backend al passo "near_mouth" -> considerata aperta."""
        if self.listener is None:
            return True, "simulated face"
        m, age, _ = self.listener.state()
        if m is None or age > self.cfg.get("max_age_s", 1.0):
            return False, "no fresh mouth data"
        return (True, "open") if m.get("bocca_aperta") else (False, "mouth closed")

    def on_find_mouth(self, msg: Message) -> Message:
        if self.listener is not None:
            return self._from_webcam(msg)
        if self.client is not None:
            return self._from_scene(msg)
        return self._from_config(msg)

    # ---------------- V4: webcam ----------------
    def _from_webcam(self, msg: Message) -> Message:
        c = self.cfg
        wait_s = c.get("wait_s", 5.0)
        max_age = c.get("max_age_s", 1.0)
        need = c.get("min_valid_streak", 15)
        min_rel = c.get("min_reliability", 0.7)

        deadline = time.monotonic() + wait_s
        asked = False
        while True:
            m, age, streak = self.listener.state()
            problem = None
            if m is None or age > max_age:
                problem = "no data from mouth tracker (is mouth_tracking.py --udp running?)"
            elif streak < need:
                problem = f"mouth measurement not stable yet ({streak}/{need} valid; {m.get('stato', '?')})"
            elif m.get("affidabilita", 0.0) < min_rel:
                problem = f"mouth measurement not reliable ({m.get('affidabilita', 0):.2f} < {min_rel})"
            if problem is None:
                break
            if time.monotonic() >= deadline:
                return msg.reply("mouth_result", ok=False, error=problem)
            if not asked:
                self.say("Please look at the camera...")
                asked = True
            self.sleep(0.1)

        if m.get("bocca_robot_m"):
            pos, calibrated = [round(float(v), 4) for v in m["bocca_robot_m"]], True
        else:
            pos, calibrated = apply_T(c["T_base_cam_placeholder"], m["bocca_camera_m"]), False
        self.say("Target position detected." + ("" if calibrated else " (webcam NOT calibrated)"))
        return msg.reply("mouth_result", {
            "position_m": pos,
            "mouth_open": bool(m.get("bocca_aperta")),
            "reliability": m.get("affidabilita"),
            "camera_position_m": m.get("bocca_camera_m"),
            "calibrated": calibrated,
            "source": "webcam_mediapipe",
        })

    # ---------------- V3: scena MuJoCo ----------------
    def _from_scene(self, msg: Message) -> Message:
        try:
            snap = self.client.snapshot(msg.task_id)
        except Exception as exc:
            return msg.reply("mouth_result", ok=False, error=f"scene error: {exc}")
        mouth = snap.get("mouth_position_m")
        if not mouth:
            return msg.reply("mouth_result", ok=False, error="no mouth point in the scene")
        self.say("Target position detected.")
        return msg.reply("mouth_result", {"position_m": mouth, "mouth_open": True, "reliability": 1.0,
                                          "calibrated": True, "source": snap.get("mouth_source")})

    # ---------------- V1/V2: config ----------------
    def _from_config(self, msg: Message) -> Message:
        person = self.scene.get("person")
        if not person:
            return msg.reply("mouth_result", ok=False, error="no person detected")
        if person.get("reliability", 1.0) < 0.6:
            return msg.reply("mouth_result", ok=False, error="mouth measurement not reliable")
        self.say("Target position detected.")
        return msg.reply("mouth_result", {
            "position_m": person["mouth_position_m"],
            "mouth_open": person.get("mouth_open", False),
            "reliability": person.get("reliability", 1.0),
            "calibrated": True,
            "source": "simulated",
        })
