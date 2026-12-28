"""Ricevitore UDP dei bicchieri visti dalla camera UGREEN (V11).

posizione_bicchiere_v3 gira nel SUO ambiente (~/cwml_venv) e manda ogni fotogramma in JSON:
    cd ~/posizione_bicchiere_v3 && ./avvia.sh --udp 127.0.0.1:5006
Questo ricevitore ascolta in un thread e tiene:
  - l'ultimo messaggio (calibrazione ArUco + bicchieri);
  - per ogni ID di bicchiere, l'ultima volta che è stato visto (così un bicchiere
    che manca per UN fotogramma non "sparisce", ma uno tolto davvero sì).
Non manda niente e non muove niente.
"""
from __future__ import annotations

import json
import socket
import threading
import time


class CupsUDPListener:
    def __init__(self, host: str = "127.0.0.1", port: int = 5006, clock=time.time, forget_s: float = 3.0):
        self.host, self.port = host, port
        self.clock = clock
        self.forget_s = forget_s          # un ID non visto da più di così viene dimenticato
        self._lock = threading.Lock()
        self.latest: dict | None = None
        self.latest_rx = 0.0
        self.count = 0
        self.cups: dict[int, dict] = {}   # id -> {"cup": {...}, "rx": t}
        self._sock = None
        self._thread = None
        self._stop = threading.Event()
        # V11.2: misure di LATENZA (ultimi 600 messaggi)
        from collections import deque
        self.lat = {"intervallo_s": deque(maxlen=600), "elaborazione_s": deque(maxlen=600),
                    "trasporto_s": deque(maxlen=600), "eta_arrivo_s": deque(maxlen=600)}
        self.latest_capture = None

    # --- usato anche dai test, senza socket ---
    def feed(self, msg: dict) -> None:
        if msg.get("tipo_messaggio") != "carebot_bicchieri":
            return
        now = self.clock()
        with self._lock:
            if self.latest is not None:
                self.lat["intervallo_s"].append(now - self.latest_rx)
            if msg.get("ms_elaborazione") is not None:
                self.lat["elaborazione_s"].append(msg["ms_elaborazione"] / 1000.0)
            if msg.get("t") is not None:
                self.lat["trasporto_s"].append(max(0.0, now - msg["t"]))
            if msg.get("t_cattura") is not None:
                self.lat["eta_arrivo_s"].append(max(0.0, now - msg["t_cattura"]))
            self.latest_capture = msg.get("t_cattura")
            self.latest, self.latest_rx = msg, now
            self.count += 1
            for c in msg.get("bicchieri", []):
                if c.get("id") is not None:
                    self.cups[int(c["id"])] = {"cup": c, "rx": now}
            self.cups = {k: v for k, v in self.cups.items() if now - v["rx"] <= self.forget_s}

    def snapshot(self) -> dict | None:
        """Ultima calibrazione + tutti i bicchieri ricordati, ognuno con 'eta_s' (da quanto non è visto)."""
        with self._lock:
            if self.latest is None:
                return None
            now = self.clock()
            cups = []
            for k, v in sorted(self.cups.items()):
                c = dict(v["cup"])
                c["eta_s"] = round(now - v["rx"], 2)
                cups.append(c)
            # V11.2: età VERA dell'informazione = da quando la foto è stata scattata (se la camera lo dice,
            # posizione_bicchiere_v3.1); con la v3 solo da quando è arrivato il messaggio (età sottostimata)
            eta_dato = (now - self.latest_capture) if self.latest_capture is not None else None
            return {"eta_messaggio_s": round(now - self.latest_rx, 2), "t_camera": self.latest.get("t"),
                    "eta_dato_s": None if eta_dato is None else round(eta_dato, 2),
                    "fotogramma": self.latest.get("fotogramma"),
                    "calibrazione": dict(self.latest.get("calibrazione") or {}), "bicchieri": cups,
                    "messaggi": self.count}

    def latency_stats(self) -> dict:
        """Statistiche MISURATE (secondi): mediana, p95, p99, massimo."""
        import numpy as np
        out = {}
        with self._lock:
            for k, v in self.lat.items():
                if len(v) >= 2:
                    a = np.array(v)
                    out[k] = {"n": len(a), "p50": round(float(np.percentile(a, 50)), 3),
                              "p95": round(float(np.percentile(a, 95)), 3), "p99": round(float(np.percentile(a, 99)), 3),
                              "max": round(float(a.max()), 3)}
        return out

    # --- socket vero ---
    def start(self) -> "CupsUDPListener":
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.settimeout(0.2)
        self._thread = threading.Thread(target=self._loop, name="cups-udp", daemon=True)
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
