"""VisionWatch (V11.1): fonte di STOP che guarda la camera UGREEN MENTRE il braccio si muove.

Come KeyboardStop/VoiceStop (safety/stop_monitor.py): può solo FERMARE, mai far ripartire.
Ferma il braccio (Safety Controller bloccato fino a "riprendi") se, durante un ciclo di bevuta:
  - i dati della camera sono vecchi (comunicazione persa / camera ferma)        -> "dati_obsoleti"
  - la calibrazione ArUco non è più valida (marker coperti, camera spostata)    -> "calibrazione"
  - PRIMA della presa: il bicchiere scelto sparisce o si sposta di più di 3 cm  -> "bicchiere"
Dalla PRIMA presa in poi il bicchiere vero sul tavolo non conta più (in simulazione la pinza tiene quello
virtuale; anche dopo averlo rimesso giù, fino alla fine di questo movimento). Bug trovato nel test "sposta":
prima il controllo ripartiva dopo il rilascio e fermava il braccio alla fine del ciclo (clear_glass).
Non guarda niente quando non c'è un bicchiere scelto (es. ritorno sicuro).
"""
from __future__ import annotations

import threading
import time


class VisionWatch:
    def __init__(self, listener, get_cup, get_backend, max_age_s: float = 1.0, max_shift_m: float = 0.03,
                 table_to_base=None, every_s: float = 0.1, start_grace_s: float = 0.5, max_photo_age_s=None,
                 max_cup_age_s: float = 1.5):
        self.listener = listener
        self.get_cup = get_cup              # callable -> {"id", "position_m", ...} oppure None
        self.get_backend = get_backend
        self.max_age_s, self.max_shift_m = max_age_s, max_shift_m
        self.max_photo_age_s = max_photo_age_s      # V11.2: None finché non è misurata
        self.max_cup_age_s = max_cup_age_s          # V11.2.1: bicchiere scelto non visto da più di così = perso
        self.t2b = table_to_base
        self.every_s = every_s
        self.start_grace_s = start_grace_s
        self._run = False
        self._th = None
        self._grasped = False               # True dalla prima presa di QUESTO movimento
        self.ages = []                      # V11.4.4: età misurate durante il movimento (solo MISURA)
        self.last_summary = None

    def check(self) -> str | None:
        """Motivo dello stop, oppure None. (Separato dal thread: i test lo chiamano direttamente.)"""
        cup = self.get_cup()
        if cup is None:
            return None
        snap = self.listener.snapshot()
        if snap is None:
            return "no camera data"
        from vision.cup_selector import stale
        self.ages.append((time.time(), snap.get("eta_messaggio_s"), snap.get("eta_dato_s")))
        why = stale(snap, self.max_age_s, self.max_photo_age_s)
        if why:
            return "camera data stale: " + why
        cal = snap.get("calibrazione") or {}
        if not cal.get("valida_per_movimento"):
            return f"ArUco calibration not valid ({cal.get('stato')}, markers {cal.get('marker_visti')})"
        backend = self.get_backend()
        if getattr(backend, "holding", False):
            self._grasped = True
        if self._grasped:
            return None
        c = next((c for c in snap.get("bicchieri", []) if c.get("id") == cup["id"]), None)
        if c is None or c.get("eta_s", 0) > self.max_cup_age_s or c.get("X_cm") is None:
            return f"selected cup #{cup['id']} lost"
        if self.t2b is not None:
            now = self.t2b.to_base(c["X_cm"], c["Y_cm"])
            p = cup["position_m"]
            shift = ((now[0] - p[0]) ** 2 + (now[1] - p[1]) ** 2) ** 0.5
            if shift > self.max_shift_m:
                return f"selected cup #{cup['id']} moved {shift * 100:.1f} cm"
        return None

    def start(self, monitor) -> None:
        self._run = True
        self._grasped = False
        self.ages = []
        t0 = time.time()

        def loop():
            while self._run and monitor.active:
                if time.time() - t0 >= self.start_grace_s:
                    why = self.check()
                    if why:
                        monitor.trigger("vision", why)
                        return
                time.sleep(self.every_s)

        self._th = threading.Thread(target=loop, name="vision-watch", daemon=True)
        self._th.start()

    def stop(self) -> None:
        self._run = False
        if self._th is not None:
            self._th.join(timeout=1.0)
        self.last_summary = self.summary()
        if self.last_summary:
            s = self.last_summary
            print(f"[camera durante il movimento] {s['n']} controlli in {s['durata_s']} s | età FOTO: media "
                  f"{s['foto_media_s']} s, p95 {s['foto_p95_s']} s, max {s['foto_max_s']} s "
                  f"(limite {self.max_photo_age_s} s) | arrivo messaggi: max {s['msg_max_s']} s"
                  f" | foto oltre 0,5 s: {s['foto_oltre_05']}")

    def summary(self) -> dict | None:
        """V11.4.4: SOLO misura (le soglie non cambiano): quanto erano vecchie le foto durante il movimento."""
        foto = sorted(a[2] for a in self.ages if a[2] is not None)
        msg = [a[1] for a in self.ages if a[1] is not None]
        if not foto:
            return None
        p95 = foto[min(len(foto) - 1, int(round(0.95 * (len(foto) - 1))))]
        return {"n": len(foto), "durata_s": round(self.ages[-1][0] - self.ages[0][0], 1),
                "foto_media_s": round(sum(foto) / len(foto), 3), "foto_p95_s": round(p95, 3),
                "foto_max_s": round(foto[-1], 3), "msg_max_s": round(max(msg), 3) if msg else None,
                "foto_oltre_05": sum(1 for f in foto if f > 0.5)}
