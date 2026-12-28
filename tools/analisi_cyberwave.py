"""V11.6 — analisi di Cyberwave PRIMA di modificare qualsiasi cosa. SOLO LETTURA, GRATIS (nessuna simulazione accesa,
nessun twin modificato). Da lanciare con il Python di cwml_venv (ha già cyberwave e mujoco; NON viene modificato):

    ~/cwml_venv/bin/python tools/analisi_cyberwave.py sonda       # cosa offre DAVVERO l'SDK installato
    ~/cwml_venv/bin/python tools/analisi_cyberwave.py backup      # backup della scena "SO-101 Bere" (JSON)
    ~/cwml_venv/bin/python tools/analisi_cyberwave.py confronta   # cloud vs modello locale di CareBot
    ~/cwml_venv/bin/python tools/analisi_cyberwave.py tutto       # le tre cose insieme

La chiave resta in ~/.config/cyberwave/api_key (non viene mai stampata).
"""
from __future__ import annotations

import inspect
import json
import math
import os
import sys
import time
from pathlib import Path

ENV_NAME = os.environ.get("CAREBOT_CW_ENV", "SO-101 Bere")
ROOT = Path(__file__).resolve().parents[1]
OUT = Path.home() / "BACKUP_CYBERWAVE"


def _cw():
    os.environ["CYBERWAVE_API_KEY"] = Path("~/.config/cyberwave/api_key").expanduser().read_text().strip()
    from cyberwave import Cyberwave
    return Cyberwave()


def _methods(obj, prefix=""):
    out = []
    for n in sorted(dir(obj)):
        if n.startswith("_"):
            continue
        try:
            a = getattr(obj, n)
        except Exception:
            continue
        if callable(a):
            try:
                sig = str(inspect.signature(a))
            except Exception:
                sig = "(...)"
            out.append(f"{prefix}{n}{sig[:110]}")
    return out


def _env_twins(cw):
    envs = {e.name: e for e in cw.environments.list()}
    if ENV_NAME not in envs:
        raise SystemExit(f'ambiente "{ENV_NAME}" non trovato. Ambienti: {sorted(envs)}')
    env = envs[ENV_NAME]
    twins = [t for t in cw.twins.list() if str(t.environment_uuid) == str(env.uuid)]
    return env, twins


def _plain(x):
    try:
        return json.loads(json.dumps(x, default=str))
    except Exception:
        return str(x)


# ------------------------------------------------------------------ sonda
def sonda(cw) -> dict:
    import cyberwave
    try:
        import importlib.metadata as md
        ver = md.version("cyberwave")
    except Exception:
        ver = getattr(cyberwave, "__version__", "?")
    rep = {"versione_sdk": ver}
    print(f"\n=== SDK cyberwave {ver} ===")
    for name in ("twins", "environments", "workflows", "controllers", "models", "assets", "projects", "mqtt"):
        obj = getattr(cw, name, None)
        rep[name] = None if obj is None else _methods(obj)
        print(f"\n--- cw.{name}: {'NON presente' if obj is None else str(len(rep[name])) + ' metodi'}")
        for m in (rep[name] or [])[:60]:
            print("   ", m)
    sims = getattr(getattr(cw, "environments", None), "simulations", None)
    rep["environments.simulations"] = None if sims is None else _methods(sims)
    print(f"\n--- cw.environments.simulations: {len(rep['environments.simulations'] or [])} metodi")
    for m in rep["environments.simulations"] or []:
        print("   ", m)
    rep["cw"] = _methods(cw)
    print("\n--- cw (client):")
    for m in rep["cw"]:
        print("   ", m)
    # oggetto Twin di alto livello (edit_position, set_joints, ...)? solo ispezione della CLASSE, niente chiamate
    try:
        from cyberwave import twin as _tw
        classes = {n: c for n, c in inspect.getmembers(_tw, inspect.isclass) if "Twin" in n}
    except Exception:
        classes = {}
    rep["classi_twin"] = {n: _methods(c) for n, c in classes.items()}
    for n, ms in rep["classi_twin"].items():
        interess = [m for m in ms if any(k in m for k in ("position", "rotation", "joint", "edit", "move", "pose", "command"))]
        print(f"\n--- classe {n}: {len(ms)} metodi, rilevanti: ")
        for m in interess:
            print("   ", m)
    # workflow e controller: SOLO elenco
    for name in ("workflows", "controllers"):
        obj = getattr(cw, name, None)
        if obj is not None and hasattr(obj, "list"):
            try:
                items = obj.list()
                rep[f"{name}_esistenti"] = [{"name": getattr(i, "name", None), "uuid": str(getattr(i, "uuid", ""))} for i in items]
                print(f"\n--- {name} nel tuo spazio: {len(items)}")
                for i in rep[f"{name}_esistenti"][:30]:
                    print("   ", i)
            except Exception as e:
                rep[f"{name}_esistenti"] = f"errore: {type(e).__name__}: {str(e)[:150]}"
                print(f"\n--- {name}.list(): {rep[f'{name}_esistenti']}")
    return rep


# ------------------------------------------------------------------ backup
def backup(cw) -> Path:
    env, twins = _env_twins(cw)
    OUT.mkdir(exist_ok=True)
    data = {"ambiente": {"name": env.name, "uuid": str(env.uuid)}, "salvato": time.strftime("%Y-%m-%d %H:%M:%S"), "twins": []}
    for t in twins:
        try:
            raw = cw.twins.get_raw(str(t.uuid)).to_dict()
        except Exception as e:
            raw = {"errore": f"{type(e).__name__}: {e}"}
        data["twins"].append({"name": t.name, "uuid": str(t.uuid), "raw": _plain(raw)})
    f = OUT / time.strftime(f"scena_{env.name.replace(' ', '_')}_%Y%m%d_%H%M%S.json")
    f.write_text(json.dumps(data, indent=1, ensure_ascii=False))
    print(f"\n=== BACKUP della scena \"{env.name}\": {len(twins)} twin -> {f}  ({f.stat().st_size // 1024} KB)")
    for t in data["twins"]:
        r = t["raw"]
        pos = {k: r.get(k) for k in ("position_x", "position_y", "position_z") if k in r} or r.get("position")
        print(f"   {t['name']:<22} pos {pos}  campi: {sorted(r)[:14]}")
    return f


# ------------------------------------------------------------------ confronto
def _schema_joints(raw):
    us = raw.get("universal_schema") or {}
    js = []
    for j in us.get("joints", []) or []:
        lim = j.get("limits") or j.get("limit") or {}
        js.append({"name": j.get("name"), "type": j.get("type"),
                   "lower": lim.get("lower", j.get("lower")), "upper": lim.get("upper", j.get("upper"))})
    acts = [{"name": a.get("name"), "joint": a.get("joint"), "type": a.get("type"),
             "kp": a.get("kp"), "ctrlrange": a.get("ctrlrange") or a.get("control_range")} for a in (us.get("actuators") or [])]
    return js, acts


def confronta(cw) -> dict:
    sys.path.insert(0, str(ROOT))
    import mujoco
    import numpy as np
    cfg = json.loads((ROOT / "config" / "carebot_v10.json").read_text())
    xml = os.path.expanduser(os.environ.get("CAREBOT_SCENE_XML") or cfg["motion"]["scene_xml"])
    m = mujoco.MjModel.from_xml_path(xml)
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    from backends.mujoco_backend import JOINTS6
    env, twins = _env_twins(cw)
    T = {t.name: t for t in twins}
    rep = {"scena_locale": xml, "giunti": [], "oggetti": [], "avvisi": []}
    print(f"\n=== CONFRONTO cloud \"{env.name}\" <-> modello locale {xml}")
    rob = T.get("so101")
    if rob is None:
        rep["avvisi"].append("twin so101 non trovato")
    else:
        raw = cw.twins.get_raw(str(rob.uuid)).to_dict()
        js, acts = _schema_joints(raw)
        rev = sorted([j for j in js if str(j["type"]).lower() == "revolute"],
                     key=lambda j: int("".join(c for c in j["name"] if c.isdigit()) or 0))
        print(f"\n--- giunti: cloud {len(rev)} revolute, attuatori {len(acts)}")
        print(f"   {'locale':<14} {'lim. locali (gradi)':<22} {'cloud':<10} {'lim. cloud (gradi)':<22} {'diff max'}")
        for k, jn in enumerate(JOINTS6):
            jid = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, jn)
            lo, hi = (math.degrees(v) for v in m.jnt_range[jid]) if jid >= 0 else (None, None)
            c = rev[k] if k < len(rev) else {}
            clo = None if c.get("lower") is None else math.degrees(float(c["lower"]))
            chi = None if c.get("upper") is None else math.degrees(float(c["upper"]))
            diff = None if None in (lo, clo, hi, chi) else round(max(abs(lo - clo), abs(hi - chi)), 1)
            row = {"locale": jn, "lim_locali": [lo, hi], "cloud": c.get("name"), "lim_cloud": [clo, chi], "diff_gradi": diff}
            rep["giunti"].append(row)
            f = lambda v: "?" if v is None else f"{v:7.1f}"
            print(f"   {jn:<14} [{f(lo)},{f(hi)}]      {str(c.get('name')):<10} [{f(clo)},{f(chi)}]      {diff}")
        rep["attuatori_cloud"] = acts
        for a in acts[:8]:
            print(f"   attuatore {a}")
        st = raw.get("joint_states") or {}
        rep["joint_states_cloud"] = _plain(st)
    # posizioni: twin del cloud vs corpi della scena locale (stesso mondo?)
    print("\n--- posizioni (metri, mondo): twin del cloud vs corpo locale")
    pairs = [("so101", "base"), ("bicchiere_acqua", "bicchiere_acqua"), ("bicchiere_succo", "bicchiere_succo"),
             ("bicchiere_vino", "bicchiere_vino"), ("bottiglia_acqua", "bottiglia"), ("persona_occhiali", None)]
    for tn, bn in pairs:
        t = T.get(tn)
        if t is None:
            print(f"   {tn:<18} NON nel cloud")
            continue
        raw = cw.twins.get_raw(str(t.uuid)).to_dict()
        pc = [raw.get(k) for k in ("position_x", "position_y", "position_z")]
        if None in pc and isinstance(raw.get("position"), dict):
            pc = [raw["position"].get(a) for a in "xyz"]
        pl = None
        if bn is not None:
            b = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, bn)
            pl = None if b < 0 else [round(float(v), 4) for v in d.xpos[b]]
        dist = None
        if pl is not None and None not in pc:
            dist = round(float(np.linalg.norm(np.array(pc, float) - np.array(pl))) * 1000, 1)
        rep["oggetti"].append({"cloud": tn, "pos_cloud": pc, "locale": bn, "pos_locale": pl, "diff_mm": dist})
        print(f"   {tn:<18} cloud {pc}   locale {bn}: {pl}   diff {dist} mm")
    sid = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, "labbro")
    if sid >= 0:
        rep["labbro_locale"] = [round(float(v), 4) for v in d.site_xpos[sid]]
        print(f"\n   labbro locale (sito): {rep['labbro_locale']}  (nel cloud la v18 aveva misurato circa (-12,-10,+4) mm)")
    return rep


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tutto"
    cw = _cw()
    rep = {}
    if cmd in ("sonda", "tutto"):
        rep["sonda"] = sonda(cw)
    if cmd in ("backup", "tutto"):
        rep["backup"] = str(backup(cw))
    if cmd in ("confronta", "tutto"):
        rep["confronto"] = confronta(cw)
    OUT.mkdir(exist_ok=True)
    f = OUT / time.strftime(f"analisi_{cmd}_%Y%m%d_%H%M%S.json")
    f.write_text(json.dumps(rep, indent=1, ensure_ascii=False, default=str))
    print(f"\n=== rapporto completo: {f}\n    (niente è stato modificato; nessuna simulazione accesa)")


if __name__ == "__main__":
    main()
