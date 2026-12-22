"""V10: backend per il SO-101 VERO (LeRobot) — o per il SO-101 FINTO (--fake-robot).

Regole in più rispetto alla simulazione:
- SOLA LETTURA per default: il robot si muove solo con --muovi-robot-vero (e conferma scritta "MUOVI").
- Il robot si muove solo se la mappa dei giunti è calibrata (lerobot.calibrated = true).
- Gemello MuJoCo: gli urti (R8) si prevedono mettendo il modello nei giunti MISURATI del robot vero.
- Inseguimento: se un motore resta indietro rispetto al comando (più di track_tol_rad per più di
  track_time_s) -> STOP: può essere bloccato da un urto, da un cavo, da una mano.
- STOP: il braccio TIENE la posizione (coppia attiva). Alla fine la coppia NON viene tolta da sola:
  il braccio, magari con il bicchiere in mano, cadrebbe.
- Lo stop da un altro thread (tastiera/voce) alza solo una bandiera: il bus seriale non è thread-safe,
  il ciclo di controllo (30 Hz) se ne accorge entro un ciclo e tiene la posizione.
"""
from __future__ import annotations

import threading
import time

import numpy as np

from backends.so101_driver import MOTORS

JOINTS6 = MOTORS


class LeRobotBackend:
    name = "lerobot"

    def __init__(self, driver, joint_map, twin=None, move: bool = False, fake: bool = False,
                 rate_hz: float = 30.0, track_tol_rad: float = 0.15, track_time_s: float = 0.3,
                 settle_s: float = 1.5, joint_tol_rad: float = 0.10, verbose: bool = False,
                 time_warp: float = 1.0):
        self.driver, self.jmap, self.twin = driver, joint_map, twin
        self.move, self.fake = move, fake
        self.rate = rate_hz
        self.track_tol, self.track_time = track_tol_rad, track_time_s
        self.settle_s, self.joint_tol = settle_s, joint_tol_rad
        self.verbose = verbose
        self.warp = time_warp if fake else 1.0     # solo per i test del robot FINTO: tutto più veloce
        self.stopped = False
        self.holding = False
        self.executed: list[str] = []
        self.report: dict = {}
        self.stop_info = None
        self.driver.connect()

    @property
    def label(self) -> str:
        what = "FAKE SO-101 (no hardware)" if self.fake else "REAL SO-101 via LeRobot"
        return f"{what} — {'MOVING' if self.move else 'READ-ONLY'}"

    @property
    def supports_collision_check(self) -> bool:
        return self.twin is not None

    def clock(self) -> float:
        return time.monotonic() * self.warp       # robot finto accelerato: anche il watchdog va in proporzione

    # ---------------- lettura ----------------
    def q6(self) -> np.ndarray:
        return np.array(self.jmap.to_model(self.driver.read()))

    def _sync_twin(self, q=None) -> None:
        if self.twin is not None:
            self.twin.set_joints(self.q6() if q is None else q, holding=self.holding)

    def sweep(self, waypoints: list[dict]) -> dict:
        self._sync_twin()
        return self.twin.sweep(waypoints)

    def check_collisions(self, waypoints: list[dict]) -> list[str]:
        return self.sweep(waypoints)["collisions"]

    def state(self) -> dict:
        q = self.q6()
        st = {"joints": [float(x) for x in q[:5]], "gripper": float(q[5]), "holding": self.holding}
        if self.twin is not None:
            self._sync_twin(q)
            t = self.twin.state()
            st.update({k: t[k] for k in ("glass_center_world", "glass_tilt_deg", "free_point_world")})
        return st

    def at_home(self, tol: float = 0.08) -> bool:
        from motion.kinematics import HOME
        return (not self.holding) and float(np.max(np.abs(self.q6()[:5] - np.array(HOME)))) < tol

    # ---------------- movimento ----------------
    def run_step(self, wp: dict) -> dict:
        if not self.move:
            return {"ok": False, "error": "READ-ONLY: robot not moved (start with --muovi-robot-vero)"}
        if not self.jmap.calibrated and not self.fake:      # V10.0.1: il robot FINTO non ha bisogno di calibrazione
            return {"ok": False, "error": "joint map not calibrated (lerobot.calibrated=false): robot not moved"}
        if self.stopped:
            return {"ok": False, "error": "backend stopped"}
        if not wp.get("joints"):
            return {"ok": False, "error": f"{wp['name']}: no joints (needs the IK plan)"}
        target = np.array([wp["joints"][j] for j in JOINTS6])
        try:
            start = self.q6()
        except Exception as exc:
            return self._fail(f"read failed before {wp['name']}: {exc}")
        T = float(wp.get("duration_s") or 1.0) / self.warp
        n = max(1, int(T * self.rate))
        closing = wp.get("gripper") == "close"
        lag, worst = 0.0, ("", 0.0)
        dt = 1.0 / self.rate
        t_next = time.monotonic()
        for i in range(1, n + 1):
            if self.stopped:
                self._hold()
                self.stop_info = {"step": wp["name"], "t": round(time.monotonic(), 3)}
                return {"ok": False, "error": "stopped during motion"}
            s = i / n
            s = s * s * (3 - 2 * s)
            cmd = start + (target - start) * s
            try:
                self.driver.write(self.jmap.to_robot(cmd))
            except Exception as exc:
                return self._fail(f"write failed during {wp['name']}: {exc}")
            t_next += dt
            time.sleep(max(0.0, t_next - time.monotonic()))
            try:
                meas = self.q6()
            except Exception as exc:
                return self._fail(f"read failed during {wp['name']}: {exc}")
            err = np.abs(cmd - meas)
            k = int(np.argmax(err[:5]))
            if err[k] > worst[1]:
                worst = (JOINTS6[k], float(err[k]))
            if err[k] > self.track_tol or (not closing and err[5] > 3 * self.track_tol):
                lag += dt * self.warp
                if lag > self.track_time:
                    j = JOINTS6[k] if err[k] > self.track_tol else "gripper"
                    return self._fail(f"{j} does not follow the command during {wp['name']} "
                                      f"({np.degrees(err[k] if j != 'gripper' else err[5]):.0f} deg behind for "
                                      f"{lag:.1f} s): blocked or collision?")
            else:
                lag = 0.0
        t_end = time.monotonic() + self.settle_s / self.warp
        while True:
            meas = self.q6()
            e5 = float(np.max(np.abs(meas[:5] - target[:5])))
            if e5 <= self.joint_tol or time.monotonic() > t_end:
                break
            time.sleep(dt)
        if e5 > self.joint_tol and wp["name"] not in ("grasp_glass", "place_glass"):
            return self._fail(f"{wp['name']}: joints not reached ({e5:.2f} rad)")
        if wp["name"] == "grasp_glass":
            self.holding = True
        if wp["name"] == "release_glass":
            self.holding = False
        self.report[wp["name"]] = {"joint_error_rad": round(e5, 3), "worst_lag": (worst[0], round(worst[1], 3))}
        if self.verbose:
            print(f"    [{'fake' if self.fake else 'SO-101'}] {wp['name']:<16} errore {e5:.3f} rad, "
                  f"ritardo massimo {worst[0]} {np.degrees(worst[1]):.1f} gradi")
        self.executed.append(wp["name"])
        return {"ok": True}

    def _fail(self, why: str) -> dict:
        self.stopped = True
        self._hold()
        return {"ok": False, "error": why}

    def _hold(self) -> None:
        """Tiene la posizione MISURATA (coppia attiva). Solo dal thread principale (bus seriale).
        In SOLA LETTURA non scrive MAI niente sui motori."""
        if not self.move:
            return
        try:
            self.driver.write(self.driver.read())
        except Exception:
            pass

    def stop(self) -> None:
        self.stopped = True
        if threading.current_thread() is threading.main_thread():
            self._hold()

    def rearm(self) -> None:
        self.stopped = False

    def close(self) -> str:
        msg = ""
        try:
            home = self.at_home()
        except Exception:
            home = False
        if not home:
            msg = ("ATTENZIONE: il braccio NON è a casa: la coppia resta attiva. Sostieni il braccio "
                   "prima di togliere l'alimentazione.")
        self.driver.disconnect()
        return msg
