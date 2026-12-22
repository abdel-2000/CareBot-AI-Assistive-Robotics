"""Ricevitore UDP delle misure di mouth_tracking_v1 (V4).

mouth_tracking_v1 gira nel SUO ambiente (~/mouth_venv) e manda ogni misura in JSON:
    ~/mouth_venv/bin/python ~/mouth_tracking_v1/mouth_tracking.py --udp 127.0.0.1:5005
Questo ricevitore ascolta in un thread e tiene l'ultima misura + quante misure
VALIDE di fila sono arrivate. Non manda niente e non muove niente.
"""
from __future__ import annotations

import json
import socket
import threading
import time


class MouthUDPListener:
    def __init__(self, host: str = "127.0.0.1", port: int = 5005, clock=time.time):
        self.host, self.port = host, port
        self.clock = clock
        self._lock = threading.Lock()
        self.latest: dict | None = None
        self.latest_rx: float = 0.0
        self.valid_streak = 0
        self.count = 0
        self._sock = None
        self._thread = None
        self._stop = threading.Event()

    # --- usato anche dai test, senza socket ---
    def feed(self, msg: dict) -> None:
        with self._lock:
            self.latest = msg
            self.latest_rx = self.clock()
            self.count += 1
            self.valid_streak = self.valid_streak + 1 if msg.get("valida") else 0

    def state(self) -> tuple[dict | None, float, int]:
        """(ultima misura, età in secondi, misure valide di fila)"""
        with self._lock:
            age = self.clock() - self.latest_rx if self.latest else float("inf")
            return self.latest, age, self.valid_streak

    # --- socket vero ---
    def start(self) -> "MouthUDPListener":
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.settimeout(0.2)
        self._thread = threading.Thread(target=self._loop, name="mouth-udp", daemon=True)
        self._thread.start()
        return self

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                data = self._sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                self.feed(json.loads(data.decode()))
            except (ValueError, UnicodeDecodeError):
                continue   # pacchetto rotto: ignorato

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            self._sock.close()
