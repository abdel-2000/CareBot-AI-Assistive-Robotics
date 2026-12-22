"""Backend "dry-run": non muove niente, controlla e registra i waypoint.

Serve per provare tutta la catena degli agenti senza simulatore e senza robot.
Non sa prevedere le collisioni (supports_collision_check = False): il Safety Controller
lo accetta SOLO perché qui non si muove niente.
"""
from __future__ import annotations

from backends.base import RobotBackend


class DryRunBackend(RobotBackend):
    name = "dry_run"
    label = "dry-run mode (no simulator, no robot)"
    supports_collision_check = False

    def __init__(self, verbose: bool = False, water=None):
        from motion.water import GlassWater
        self.verbose = verbose
        self.executed: list[str] = []
        self.stopped = False
        self.water = water or GlassWater()      # V8.1: senza simulatore usa l'inclinazione del piano

    def drink_summary(self) -> dict:
        return self.water.summary()

    def run_step(self, wp: dict) -> dict:
        if wp.get("xyz") is not None and len(wp["xyz"]) != 3:
            return {"ok": False, "error": f"bad waypoint {wp['name']}"}
        self.executed.append(wp["name"])
        if wp.get("sip") and wp.get("hold_s"):
            self.water.drink(float(wp.get("tilt_deg", 0.0)), wp["sip"])
        if self.verbose:
            print(f"    [dry-run] {wp['name']:<15} xyz={wp.get('xyz')} gripper={wp.get('gripper')} "
                  f"t={wp.get('duration_s')}s{'  (vicino alla persona)' if wp.get('near_person') else ''}")
        return {"ok": True}

    def stop(self) -> None:
        self.stopped = True

    def rearm(self) -> None:
        self.stopped = False
