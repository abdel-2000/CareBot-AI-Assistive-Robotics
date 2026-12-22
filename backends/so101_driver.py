"""V10: collegamento al SO-101 vero (LeRobot) e un SO-101 FINTO per provare tutto senza hardware.

Le due classi hanno la stessa interfaccia:
    connect()            -> collega (NON calibra: la calibrazione si fa a mano con lerobot-calibrate)
    read() -> dict       -> {"shoulder_pan": gradi, ..., "gripper": 0..100}   (come LeRobot, use_degrees=True)
    write(dict)          -> comanda le posizioni (stesse unità). LeRobot limita il salto con max_relative_target.
    torque_off()         -> motori liberi (SOLO con il braccio a casa e sostenuto!)
    disconnect()         -> chiude la porta SENZA togliere la coppia (il braccio non cade)
"""
from __future__ import annotations

import threading
import time

MOTORS = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]


class SO101Driver:
    """SO-101 vero via LeRobot. Funziona con le versioni vecchie (SO101Follower) e nuove (SOFollower)."""

    def __init__(self, port: str, robot_id: str = "carebot_so101", max_relative_target_deg: float = 5.0):
        self.port, self.robot_id, self.max_rel = port, robot_id, max_relative_target_deg
        self.robot = None

    def _make(self):
        errors = []
        try:                                                       # LeRobot 0.3/0.4
            from lerobot.robots.so101_follower import SO101Follower, SO101FollowerConfig
            cfg = SO101FollowerConfig(port=self.port, id=self.robot_id, use_degrees=True,
                                      max_relative_target=self.max_rel, disable_torque_on_disconnect=False)
            return SO101Follower(cfg)
        except Exception as exc:
            errors.append(f"so101_follower: {type(exc).__name__}: {exc}")
        try:                                                       # LeRobot più recenti
            from lerobot.robots.so_follower import SOFollower, SOFollowerRobotConfig
            cfg = SOFollowerRobotConfig(robot_type="so101_follower", port=self.port, id=self.robot_id,
                                        use_degrees=True, max_relative_target=self.max_rel,
                                        disable_torque_on_disconnect=False)
            return SOFollower(cfg)
        except Exception as exc:
            errors.append(f"so_follower: {type(exc).__name__}: {exc}")
        raise RuntimeError("LeRobot non trovato o versione diversa. Installalo in un ambiente SEPARATO "
                           "(~/lerobot_venv, pip install 'lerobot[feetech]'). Dettagli: " + " | ".join(errors))

    def connect(self) -> None:
        self.robot = self._make()
        try:
            self.robot.connect(calibrate=False)                   # MAI calibrare in automatico
        except TypeError:
            self.robot.connect()
        if hasattr(self.robot, "is_calibrated") and not self.robot.is_calibrated:
            self.disconnect()
            raise RuntimeError(f"SO-101 '{self.robot_id}' non calibrato: esegui prima lerobot-calibrate "
                               f"(--robot.type=so101_follower --robot.port={self.port} --robot.id={self.robot_id})")

    def read(self) -> dict:
        obs = self.robot.get_observation()
        return {m: float(obs[f"{m}.pos"]) for m in MOTORS}

    def write(self, pos: dict) -> dict:
        sent = self.robot.send_action({f"{m}.pos": float(v) for m, v in pos.items()})
        return {k.replace(".pos", ""): float(v) for k, v in (sent or {}).items()}

    def torque_off(self) -> None:
        bus = getattr(self.robot, "bus", None)
        if bus is not None and hasattr(bus, "disable_torque"):
            bus.disable_torque()

    def disconnect(self) -> None:
        if self.robot is not None:
            try:
                self.robot.disconnect()
            finally:
                self.robot = None


class FakeSO101:
    """SO-101 FINTO: i motori vanno verso il comando a velocità limitata, come quelli veri.
    Per i test si possono simulare guasti: motore bloccato, lettura che fallisce, ostacolo."""

    def __init__(self, start: dict | None = None, speed_deg_s: float = 90.0, max_relative_target_deg: float = 5.0):
        self.pos = dict(start or {m: 0.0 for m in MOTORS})
        self.cmd = dict(self.pos)
        self.speed = speed_deg_s
        self.max_rel = max_relative_target_deg
        self.t = time.time()
        self.connected = False
        self.torque = True
        self.stuck: set[str] = set()          # motori bloccati (es. urto)
        self.fail_reads = 0                   # quante letture faranno errore
        self.writes = 0
        self.lock = threading.Lock()

    def _advance(self) -> None:
        now = time.time()
        dt, self.t = now - self.t, now
        if not self.torque:
            return
        for m in MOTORS:
            if m in self.stuck:
                continue
            d = self.cmd[m] - self.pos[m]
            step = self.speed * dt
            self.pos[m] += max(-step, min(step, d))

    def connect(self) -> None:
        self.connected = True
        self.t = time.time()

    def read(self) -> dict:
        with self.lock:
            if not self.connected:
                raise RuntimeError("not connected")
            if self.fail_reads > 0:
                self.fail_reads -= 1
                raise IOError("lettura dal bus fallita (simulata)")
            self._advance()
            return dict(self.pos)

    def write(self, pos: dict) -> dict:
        with self.lock:
            if not self.connected:
                raise RuntimeError("not connected")
            self._advance()
            sent = {}
            for m, v in pos.items():               # come max_relative_target di LeRobot
                cur = self.pos[m]
                v = cur + max(-self.max_rel, min(self.max_rel, v - cur))
                self.cmd[m] = sent[m] = v
            self.writes += 1
            return sent

    def torque_off(self) -> None:
        self.torque = False

    def disconnect(self) -> None:
        self.connected = False
