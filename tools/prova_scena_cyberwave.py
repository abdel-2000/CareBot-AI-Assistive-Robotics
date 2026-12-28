"""V11.6 — fase 2: tre prove GRATIS (nessuna simulazione) per decidere l'architettura finale.

    ~/cwml_venv/bin/python tools/prova_scena_cyberwave.py metodi     # metodi dell'oggetto Twin (solo lettura)
    ~/cwml_venv/bin/python tools/prova_scena_cyberwave.py workflow   # com'è fatto un workflow esistente (solo lettura)
    ~/cwml_venv/bin/python tools/prova_scena_cyberwave.py sposta     # sposta bicchiere_vino di +1 cm e lo RIMETTE
    ~/cwml_venv/bin/python tools/prova_scena_cyberwave.py tutto

'sposta' modifica la scena per pochi secondi: prima controlla che ci sia il backup in ~/BACKUP_CYBERWAVE,
alla fine rimette la posizione di partenza e la rilegge. Se qualcosa va storto stampa il comando per rimetterla.
"""
from __future__ import annotations

import inspect
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analisi_cyberwave import OUT, _cw, _env_twins, _methods, _plain  # noqa: E402


def metodi(cw, T):
    rob = T["so101"]
    print("\n=== oggetto Twin di alto livello: cw.twin(twin_id=...) (solo creazione, nessun comando)")
    try:
        tw = cw.twin(twin_id=str(rob.uuid))
        print(f"   classe: {type(tw).__module__}.{type(tw).__name__}")
        ms = _methods(tw)
        for m in ms:
            if any(k in m for k in ("position", "rotation", "edit", "move", "joint", "pose", "command", "scale", "publish")):
                print("   ", m)
        return {"classe": f"{type(tw).__module__}.{type(tw).__name__}", "metodi": ms}
    except Exception as e:
        print(f"   errore: {type(e).__name__}: {e}")
        return {"errore": str(e)}


def workflow(cw):
    print("\n=== workflow esistenti: struttura (solo lettura)")
    out = {}
    for w in cw.workflows.list():
        if w.name in ("Voice Twin Controller", "SENTINEL G1 — Emergency Stop & Safe Recovery", "Hardware Sorting Pick-and-Place"):
            try:
                g = cw.workflows.get(str(w.uuid))
                d = None
                for attr in ("to_dict", "model_dump", "dict"):
                    if hasattr(g, attr):
                        d = getattr(g, attr)()
                        break
                d = d if d is not None else {k: getattr(g, k) for k in dir(g) if not k.startswith("_") and not callable(getattr(g, k))}
                d = _plain(d)
                out[w.name] = d
                print(f"\n--- {w.name}: campi {sorted(d)[:25]}")
                for k in ("nodes", "steps", "definition", "graph", "trigger", "triggers"):
                    if k in d:
                        v = d[k]
                        print(f"   {k}: {json.dumps(v, ensure_ascii=False)[:1200]}")
                print(f"   metodi dell'oggetto: {[m.split('(')[0] for m in _methods(g)]}")
            except Exception as e:
                out[w.name] = f"errore: {e}"
                print(f"   {w.name}: errore {type(e).__name__}: {e}")
    return out


def _pos(cw, uuid):
    r = cw.twins.get_raw(uuid).to_dict()
    return [r.get("position_x"), r.get("position_y"), r.get("position_z")]


def sposta(cw, T):
    if not list(OUT.glob("scena_*.json")):
        raise SystemExit("manca il backup della scena: prima  tools/analisi_cyberwave.py backup")
    t = T["bicchiere_vino"]
    u = str(t.uuid)
    p0 = _pos(cw, u)
    print(f"\n=== prova di spostamento di un twin (bicchiere_vino): partenza {p0}")
    res = {"partenza": p0, "metodi": {}}
    print(f"   (se si interrompe, per rimetterlo: cw.twins.update('{u}', position_x={p0[0]}, position_y={p0[1]}, position_z={p0[2]}))")
    try:
        try:
            cw.twins.update(u, position_x=p0[0] + 0.01)
            time.sleep(1.0)
            p1 = _pos(cw, u)
            ok = p1[0] is not None and abs(p1[0] - (p0[0] + 0.01)) < 1e-4
            res["metodi"]["twins.update(position_x=...)"] = {"letto": p1, "funziona": ok}
            print(f"   cw.twins.update(position_x=+1 cm) -> riletto {p1}  {'FUNZIONA' if ok else 'NON cambia'}")
            print("   >>> guarda ADESSO l'editor Cyberwave: il bicchiere di vino si è spostato di 1 cm? (5 secondi)")
            time.sleep(5)
        except Exception as e:
            res["metodi"]["twins.update(position_x=...)"] = f"errore: {type(e).__name__}: {str(e)[:200]}"
            print(f"   cw.twins.update: errore {type(e).__name__}: {str(e)[:200]}")
    finally:
        try:
            cw.twins.update(u, position_x=p0[0], position_y=p0[1], position_z=p0[2])
        except Exception as e:
            print(f"   !!! non riesco a rimetterlo: {e}")
        time.sleep(1.0)
        p2 = _pos(cw, u)
        back = all(a is not None and abs(a - b) < 1e-4 for a, b in zip(p2, p0))
        res["rimesso"] = {"letto": p2, "ok": back}
        print(f"   rimesso: {p2}  {'OK' if back else '!!! DIVERSO dalla partenza: controlla nell editor'}")
    return res


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tutto"
    cw = _cw()
    env, twins = _env_twins(cw)
    T = {t.name: t for t in twins}
    rep = {}
    if cmd in ("metodi", "tutto"):
        rep["metodi"] = metodi(cw, T)
    if cmd in ("workflow", "tutto"):
        rep["workflow"] = workflow(cw)
    if cmd in ("sposta", "tutto"):
        rep["sposta"] = sposta(cw, T)
    f = OUT / time.strftime(f"prova_scena_{cmd}_%Y%m%d_%H%M%S.json")
    f.write_text(json.dumps(rep, indent=1, ensure_ascii=False, default=str))
    print(f"\n=== rapporto: {f}   (nessuna simulazione accesa)")


if __name__ == "__main__":
    main()
