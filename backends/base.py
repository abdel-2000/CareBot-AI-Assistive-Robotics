"""Interfaccia comune dei backend del robot.

Ogni backend (dry-run, MuJoCo, Cyberwave, LeRobot) deve avere gli stessi metodi.
Così gli agenti non cambiano quando cambiamo robot.

V6.1: il movimento si esegue UN PASSO ALLA VOLTA (run_step), così il Safety Controller
può controllare stop, tracking e timeout PRIMA DI OGNI PASSO.
"""
from __future__ import annotations


class RobotBackend:
    name = "base"
    label = "base backend"
    supports_collision_check = False   # True solo se il backend sa prevedere le collisioni (es. MuJoCo)

    def run_step(self, wp: dict) -> dict:
        """Esegue un solo waypoint. Restituisce {"ok": bool, "error": str}."""
        raise NotImplementedError

    def check_collisions(self, waypoints: list[dict]) -> list[str]:
        """Lista delle collisioni previste (vuota = nessuna). Solo se supports_collision_check."""
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError
