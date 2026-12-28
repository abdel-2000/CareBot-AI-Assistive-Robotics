"""Camera UGREEN FINTA (V11): manda via UDP gli stessi messaggi di posizione_bicchiere_v3,
con i 3 bicchieri della prova vera del 24 dicembre (blu scuro 20%, vuoto 8%, acqua 58%).
Serve SOLO a provare CareBot senza camera. Non usa YOLO, non muove niente.

    python vision/finto_ugreen.py                       # scena normale
    python vision/finto_ugreen.py --scena due_acque     # due bicchieri d'acqua -> CareBot deve chiedere
    python vision/finto_ugreen.py --scena togli --dopo 8   # dopo 8 s il bicchiere d'acqua sparisce
    python vision/finto_ugreen.py --scena marker --dopo 8  # dopo 8 s i marker non si vedono più
    python vision/finto_ugreen.py --scena sposta --dopo 8  # dopo 8 s l'acqua si sposta piano (stesso ID)
    kill -USR1 <pid>   -> l'evento (togli / marker / sposta) parte SUBITO (per i test durante il movimento)
"""
from __future__ import annotations

import argparse
import json
import socket
import time

BASE = [
    {"id": 1, "X_cm": 4.5, "Y_cm": 15.9, "stato": "pieno", "tipo": "scuro: caffe / cola / te",
     "contenuto": "liquido_scuro", "livello": 20, "confidenza": 0.89},
    {"id": 2, "X_cm": 16.4, "Y_cm": 12.9, "stato": "vuoto", "tipo": "vuoto", "contenuto": "vuoto",
     "livello": 8, "confidenza": 0.86},
    {"id": 3, "X_cm": 25.5, "Y_cm": 7.5, "stato": "pieno", "tipo": "acqua (trasparente)",
     "contenuto": "liquido_trasparente", "livello": 58, "confidenza": 0.87},
]


def messaggio(n: int, t0: float, scena: str, dopo: float, livello: int | None = None) -> dict:
    trascorso = time.time() - t0
    cups = [dict(c, Z_cm=None, z_valida=False, livello_ora=c["livello"], punteggio_liquido=0.87,
                 visto_da_s=round(trascorso, 1)) for c in BASE]
    if livello is not None:                       # V11.2: es. 85 (il 58% vero è troppo poco per bere a 40 gradi)
        cups[2].update(livello=livello, livello_ora=livello)
    cal = {"stato": "ok", "marker_visti": [0, 1, 2, 3], "eta_fotogrammi": 0, "eta_s": 0.0,
           "spostamento_marker_px": 0.0, "camera_spostata": False, "valida_per_movimento": True,
           "misure_cm": [38.0, 25.0], "riferimento": "tavolo: origine = centro marker ID0"}
    if scena == "due_acque":
        cups.append(dict(cups[2], id=4, X_cm=30.0, Y_cm=18.0, livello=40, livello_ora=40))
    if trascorso > dopo:
        if scena == "togli":
            cups = [c for c in cups if c["id"] != 3]
        elif scena == "marker":
            cal.update(stato="vecchia", marker_visti=[0, 2], eta_fotogrammi=n, valida_per_movimento=False)
        elif scena == "sposta":
            cups[2].update(X_cm=round(25.5 - min(8.0, (trascorso - dopo) * 1.0), 1))
    tc = time.time() - 0.6                        # V11.2: come la v3.1 su CPU (0,6 s di elaborazione)
    return {"tipo_messaggio": "carebot_bicchieri", "versione": 3, "t": round(time.time(), 3), "fotogramma": n,
            "t_cattura": round(tc, 3), "ms_elaborazione": 600,
            "camera": "FINTA", "calibrazione": cal, "bicchieri": cups}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--udp", default="127.0.0.1:5006")
    ap.add_argument("--scena", choices=["normale", "due_acque", "togli", "marker", "sposta"], default="normale")
    ap.add_argument("--dopo", type=float, default=8.0)
    ap.add_argument("--hz", type=float, default=2.0)
    ap.add_argument("--secondi", type=float, default=0, help="0 = per sempre")
    ap.add_argument("--livello", type=int, default=None, help="V11.2: livello del bicchiere d'acqua (%%), es. 85")
    a = ap.parse_args()
    h, p = a.udp.rsplit(":", 1)
    s, dest = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), (h, int(p))
    t0, n = time.time(), 0
    import signal
    stato = {"dopo": a.dopo}

    def subito(*_):
        stato["dopo"] = time.time() - t0
        print(f"evento '{a.scena}' adesso ({stato['dopo']:.1f} s)", flush=True)
    signal.signal(signal.SIGUSR1, subito)
    print(f"camera FINTA -> {a.udp}  scena={a.scena}")
    while not a.secondi or time.time() - t0 < a.secondi:
        n += 1
        s.sendto(json.dumps(messaggio(n, t0, a.scena, stato["dopo"], a.livello)).encode(), dest)
        time.sleep(1 / a.hz)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
