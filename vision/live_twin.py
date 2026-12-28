"""Gemello IN DIRETTA (V11.3.1): MuJoCo segue il tavolo vero anche quando non si chiede niente.

Mentre CareBot aspetta un comando, ogni 0,5 s guarda l'ultima foto della camera (posizione_bicchiere_v3_1).
Se i bicchieri sono cambiati (uno spostato di più di 1,5 cm dall'ultimo aggiornamento, tolti, aggiunti,
contenuto diverso, livello diverso di più di 10 punti) — un bicchiere fermo che "trema" di qualche mm non
fa aggiornare niente —
rimette i bicchieri del gemello come sul tavolo vero:
  - bicchiere con liquido trasparente -> bicchiere d'acqua della scena (livello STIMATO da SPILL);
  - liquido scuro -> bicchiere blu con liquido marrone; vuoto -> bicchiere vuoto; il resto via dal tavolo;
  - marker ArUco e bordo del tavolo (solo grafica).
Sicurezza: lo fa SOLO con il braccio in HOME, a pinza vuota, calibrazione valida e dati freschi, e MAI
mentre un comando è in corso: un lucchetto (busy) lo blocca dall'arrivo del comando alla fine del movimento.
Non manda niente al robot e non cambia niente della pianificazione (che risincronizza comunque da sola).
"""
from __future__ import annotations

import contextlib
import threading
import time


class LiveTwin:
    def __init__(self, listener, table_to_base, backend, every_s: float = 0.5, min_move_cm: float = 1.5,
                 max_age_s: float = 0.8, log=print, zone=None):
        self.listener, self.t2b, self.be = listener, table_to_base, backend
        self.every_s, self.min_move_cm, self.max_age_s = every_s, min_move_cm, max_age_s
        self.log = log
        self.lock = threading.Lock()
        self._sig = None
        self._run = False
        self._th = None
        self._centered = False
        self.updates = 0
        self.zone = zone                         # V11.4: stessa mappa della camera (per il disegno)

    @contextlib.contextmanager
    def busy(self):
        """Da usare intorno a OGNI comando: il gemello in diretta si ferma finché il comando non è finito."""
        with self.lock:
            yield
        self._sig = None                         # dopo un comando ricontrolla tutto

    def _signature(self, cups, cal):
        return {"misure": tuple(cal.get("misure_cm") or ()),
                "cups": [(c.get("contenuto"), c["X_cm"], c["Y_cm"], c.get("livello")) for c in cups]}

    def _changed(self, new) -> bool:
        """Cambiato davvero? (soglie, non arrotondamenti: niente aggiornamenti continui per il tremolio)"""
        old = self._sig
        if old is None or old["misure"] != new["misure"] or len(old["cups"]) != len(new["cups"]):
            return True
        left = list(old["cups"])
        for cont, x, y, lv in new["cups"]:
            same = [o for o in left if o[0] == cont]
            if not same:
                return True
            o = min(same, key=lambda o: (o[1] - x) ** 2 + (o[2] - y) ** 2)
            if ((o[1] - x) ** 2 + (o[2] - y) ** 2) ** 0.5 > self.min_move_cm:
                return True
            if lv is not None and o[3] is not None and abs(lv - o[3]) > 10:
                return True
            left.remove(o)
        return False

    def step(self) -> bool:
        """Un controllo (chiamato dal thread; nei test direttamente). True se il gemello è stato aggiornato."""
        if getattr(self.be, "_overlay_dirty", False) and getattr(self.be, "viewer", None) is not None:
            self.be.refresh_overlay()                # V11.4: tasto 9 (scritte sì/no) a robot fermo
            self.be.viewer.sync()
        snap = self.listener.snapshot()
        if snap is None:
            return False
        from vision.cup_selector import info_age
        cal = snap.get("calibrazione") or {}
        if info_age(snap) > self.max_age_s or not cal.get("valida_per_movimento"):
            return False
        cups = [c for c in snap.get("bicchieri", []) if c.get("X_cm") is not None and c.get("eta_s", 0) <= 1.0]
        sig = self._signature(cups, cal)
        if not self._changed(sig):
            return False
        if getattr(self.be, "holding", False) or not self.be.at_home():
            return False
        water = next((c for c in cups if c.get("contenuto") == "liquido_trasparente"), None)
        others = [{"position_m": self.t2b.to_base(c["X_cm"], c["Y_cm"]), "contenuto": c.get("contenuto"),
                   "livello": c.get("livello")} for c in cups if c is not water]
        glass = self.t2b.to_base(water["X_cm"], water["Y_cm"]) if water else None
        r = self.be.place_cups(glass, [o["position_m"] for o in others], others)
        if water and water.get("livello") is not None and getattr(self.be, "water", None) is not None:
            self.be.water.set_fraction(water["livello"] / 100.0)
            self.be._update_water()
        m = cal.get("misure_cm")
        if m and None not in m[:2] and hasattr(self.be, "show_table"):
            W, D = float(m[0]), float(m[1])
            self.be.show_table({"markers_m": [self.t2b.to_base_plane(X, Y) for X, Y in ((0, 0), (W, 0), (0, D), (W, D))],
                                "yaw_rad": self.t2b.yaw_rad(), "marker_cm": 6.0})
            if hasattr(self.be, "set_overlay"):                      # V11.4: come la finestra della camera
                from vision.twin_overlay import build
                self.be.set_overlay(build(self.t2b, [W, D], self.zone, cups))
            self._center_view()
        if getattr(self.be, "viewer", None) is not None:
            self.be.viewer.sync()
        self._sig = sig
        self.updates += 1
        desc = ", ".join(f"{c.get('contenuto')} ({c['X_cm']:.0f},{c['Y_cm']:.0f})" for c in cups)
        self.log(f"[gemello] aggiornato dalla camera: {desc}" + ("" if r.get("ok") else f" — {r.get('error')}"))
        if r.get("ok") and hasattr(self.be, "sync_cloud_scene"):             # V11.7: stessa cosa nella scena Cyberwave
            try:
                msg = self.be.sync_cloud_scene()
            except Exception as exc:
                msg = f"scena Cyberwave NON aggiornata ({type(exc).__name__}: {str(exc)[:120]})"
            if msg:
                self.log(f"[cyberwave] {msg}")
        return True

    def _center_view(self) -> None:
        v = getattr(self.be, "viewer", None)
        if v is None or self._centered or not getattr(self.be, "table_shown", None):
            return
        import numpy as np
        w = np.array(self.be.table_shown["markers_world"])
        with v.lock():
            v.cam.lookat[:] = w.mean(0)
            v.cam.distance, v.cam.elevation, v.cam.azimuth = 0.75, -40.0, 200.0
        self._centered = True

    def _loop(self) -> None:
        while self._run:
            if self.lock.acquire(blocking=False):
                try:
                    self.step()
                except Exception as exc:              # il gemello in diretta non deve mai bloccare CareBot
                    self.log(f"[gemello] errore ({type(exc).__name__}: {exc})")
                finally:
                    self.lock.release()
            time.sleep(self.every_s)

    def start(self) -> "LiveTwin":
        self._run = True
        self._th = threading.Thread(target=self._loop, name="live-twin", daemon=True)
        self._th.start()
        return self

    def stop(self) -> None:
        self._run = False
        if self._th is not None:
            self._th.join(timeout=2.0)
