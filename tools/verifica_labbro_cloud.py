"""V11.11 — VERIFICA del labbro e del bicchiere NEL CLOUD, prima di bere. SOLO LETTURA, GRATIS
(nessuna simulazione accesa, nessun twin modificato). Con il Python di cwml_venv:

    ~/cwml_venv/bin/python tools/verifica_labbro_cloud.py

Cosa fa:
  1. legge dal cloud i twin persona_occhiali, bicchiere_acqua, flusso_acqua, flusso_bocca (se c'è): posizione,
     rotazione, giunti, motori e TUTTE le geometrie (collisioni e grafica) dello schema;
  2. cerca nello schema della persona i pezzi del labbro / della bocca e calcola dove sono nel mondo;
  3. confronta con il gemello locale di CareBot (punto "labbro" della scena) e con il labbro della v18;
  4. dice il raggio vero del bicchiere d'acqua del cloud (bordo del bicchiere);
  5. elenca i metodi dell'SDK per creare/aggiornare asset (serve per il flusso grafico).
Salva tutto in ~/BACKUP_CYBERWAVE/verifica_labbro_<ora>.json. Se trova il labbro nello schema scrive anche
~/BACKUP_CYBERWAVE/labbro_cloud.json, che CareBot V11.11 usa al posto del valore della v18.
"""
from __future__ import annotations

import inspect
import json
import math
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = Path.home() / "BACKUP_CYBERWAVE"
PAROLE = ("labbr", "lip", "bocca", "mouth", "testa", "viso", "faccia", "mento", "head", "face")
LABBRO_V18 = [0.4965542507532735, 0.0, 1.018]


def _plain(x):
    try:
        return json.loads(json.dumps(x, default=str))
    except Exception:
        return str(x)


def _q2m(w, x, y, z):
    n = math.sqrt(w * w + x * x + y * y + z * z) or 1.0
    w, x, y, z = w / n, x / n, y / n, z / n
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
            [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
            [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]]


def _mv(M, v):
    return [sum(M[i][k] * v[k] for k in range(3)) for i in range(3)]


def _cerca(o, path="", out=None):
    """tutte le voci dello schema il cui nome contiene una delle PAROLE"""
    out = [] if out is None else out
    if isinstance(o, dict):
        nome = str(o.get("name", ""))
        if nome and any(p in nome.lower() for p in PAROLE):
            out.append({"percorso": path, "voce": o})
        for k, v in o.items():
            _cerca(v, f"{path}/{k}", out)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            _cerca(v, f"{path}/{i}", out)
    return out


def _xyz(d):
    if isinstance(d, dict):
        if all(k in d for k in "xyz"):
            return [float(d[k]) for k in "xyz"]
        for k in ("xyz", "position", "pos"):
            if k in d:
                return _xyz(d[k])
    if isinstance(d, (list, tuple)) and len(d) == 3:
        return [float(v) for v in d]
    return None


def _labbro_dallo_schema(us: dict, pose: dict):
    """prova a trovare il box del labbro (link 'labbro' o collisione 'box_labbro') e la sua posizione nel mondo.
    Funziona se lo schema ha i link con 'collisions' [{geometry: {type box, size}, origin/pose}] e i giunti con
    origin dal genitore (come l'URDF convertito). Se il formato è diverso ritorna None e i dati restano nel JSON."""
    links = {l.get("name"): l for l in (us.get("links") or []) if isinstance(l, dict)}
    joints = [j for j in (us.get("joints") or []) if isinstance(j, dict)]
    parent_of = {}
    for j in joints:
        ch, pa = j.get("child"), j.get("parent")
        ch = ch.get("link") if isinstance(ch, dict) else ch
        pa = pa.get("link") if isinstance(pa, dict) else pa
        org = _xyz(j.get("origin") or j.get("pose") or {}) or [0.0, 0.0, 0.0]
        if ch:
            parent_of[ch] = (pa, org)
    cand = None
    for ln, l in links.items():
        for c in (l.get("collisions") or l.get("collision") or []):
            if not isinstance(c, dict):
                continue
            nome = f"{ln}/{c.get('name', '')}".lower()
            if "labbr" in nome or "lip" in nome:
                cand = (ln, c)
                break
        if cand:
            break
    if cand is None:
        return None
    ln, c = cand
    g = c.get("geometry") or {}
    size = _xyz(g.get("size") or g.get("box", {}).get("size") if isinstance(g, dict) else None)
    org = _xyz(c.get("origin") or c.get("pose") or {}) or [0.0, 0.0, 0.0]
    p = list(org)
    k, giro = ln, 0
    while k in parent_of and giro < 20:                 # risale la catena (solo traslazioni: giunti con rpy 0)
        pa, o = parent_of[k]
        p = [p[i] + o[i] for i in range(3)]
        k, giro = pa, giro + 1
    M = _q2m(*pose["rot"])
    centro = [pose["pos"][i] + v for i, v in enumerate(_mv(M, p))]
    out = {"link": ln, "collisione": _plain(c), "centro_box_mondo": [round(v, 4) for v in centro]}
    if size:
        # URDF: size = lati interi. Punta del labbro = faccia verso il robot (-x della persona) e lato in alto
        half = [s / 2 for s in size]
        punta = [centro[0] - half[0], centro[1], centro[2] + half[2]]
        out["punta_labbro_mondo"] = [round(v, 4) for v in punta]
        out["nota"] = ("punta = faccia verso il robot (-x) e lato alto del box, con size = lati interi (URDF). "
                       "Se lo schema usa i mezzi lati, la punta va ricalcolata.")
    return out


def main() -> int:
    os.environ["CYBERWAVE_API_KEY"] = Path("~/.config/cyberwave/api_key").expanduser().read_text().strip()
    from cyberwave import Cyberwave
    cw = Cyberwave()
    try:
        cfg = json.loads((ROOT / "config" / "carebot_v10.json").read_text())
    except Exception:
        cfg = {}
    env_name = os.environ.get("CAREBOT_CW_ENV") or cfg.get("cyberwave", {}).get("ambiente", "SO-101 Bere (Copy)")
    envs = {e.name: e for e in cw.environments.list()}
    if env_name not in envs:
        print(f'ambiente "{env_name}" non trovato. Ambienti: {sorted(envs)}')
        return 1
    env = envs[env_name]
    T = {t.name: t for t in cw.twins.list() if str(t.environment_uuid) == str(env.uuid)}
    print(f'== ambiente "{env_name}": {len(T)} twin: {sorted(T)}')
    rep = {"ambiente": env_name, "ora": time.strftime("%Y-%m-%d %H:%M:%S"), "twin": {}}
    for nome in ("persona_occhiali", "bicchiere_acqua", "flusso_acqua", "flusso_bocca", "so101"):
        t = T.get(nome)
        if t is None:
            print(f"-- {nome}: NON c'è")
            continue
        r = cw.twins.get_raw(str(t.uuid)).to_dict()
        us = r.get("universal_schema") or {}
        pos = [float(r.get(f"position_{a}") or 0.0) for a in "xyz"]
        rot = [float(r.get(f"rotation_{a}") if r.get(f"rotation_{a}") is not None else (1.0 if a == "w" else 0.0))
               for a in "wxyz"]
        att = [a.get("joint") for a in (us.get("actuators") or [])]
        giunti = [{k: j.get(k) for k in ("name", "type", "axis", "limit", "origin", "parent", "child") if k in j}
                  for j in (us.get("joints") or []) if isinstance(j, dict)]
        print(f"-- {nome}: posizione {[round(v, 4) for v in pos]}, rotazione wxyz {[round(v, 4) for v in rot]}, "
              f"{len(us.get('links') or [])} link, {len(giunti)} giunti, motori {att}")
        voce = {"posizione": pos, "rotazione_wxyz": rot, "motori": att, "giunti": _plain(giunti),
                "schema": _plain(us), "pezzi_viso": _plain(_cerca(us)) if nome == "persona_occhiali" else None}
        if nome == "persona_occhiali":
            for c in voce["pezzi_viso"][:30]:
                v = c["voce"]
                print(f"     {c['percorso']}: {v.get('name')} " + json.dumps(
                    {k: v[k] for k in ("type", "geometry", "origin", "pose", "size", "axis", "limit") if k in v},
                    default=str)[:220])
            lab = _labbro_dallo_schema(us, {"pos": pos, "rot": rot})
            voce["labbro"] = lab
            if lab:
                print(f"   labbro nello schema: link {lab['link']}, centro del box {lab['centro_box_mondo']}"
                      + (f", PUNTA {lab['punta_labbro_mondo']}" if lab.get("punta_labbro_mondo") else ""))
            else:
                print("   labbro: non trovato con il formato URDF previsto -> i pezzi del viso sono nel file JSON")
        if nome == "bicchiere_acqua":
            dischi = [a for a in att if str(a).startswith("acqua_")]
            raggi = []
            for l in (us.get("links") or []):
                for c in (l.get("collisions") or []) if isinstance(l, dict) else []:
                    g = c.get("geometry") or {}
                    if isinstance(g, dict) and str(g.get("type", "")).lower() == "cylinder" and g.get("radius"):
                        raggi.append(float(g["radius"]))
            voce["raggi_collisione_m"] = raggi
            print(f"   bicchiere: {len(dischi)} dischi con motore, raggi delle collisioni {raggi} m "
                  f"(CareBot V11.11 usa {0.025 if len(dischi) >= 15 else 0.030} m per il bordo del cloud)")
        rep["twin"][nome] = voce
    # gemello locale
    try:
        import mujoco
        from carebot import load_config as _lc
        c2 = _lc()
        m = mujoco.MjModel.from_xml_path(os.path.expanduser(c2["motion"]["scene_xml"]))
        d = mujoco.MjData(m)
        mujoco.mj_forward(m, d)
        s = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, "labbro")
        pb = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "persona")
        loc = [round(float(v), 4) for v in d.site_xpos[s]]
        rep["gemello_locale"] = {"labbro": loc, "persona": [round(float(v), 4) for v in d.xpos[pb]]}
        print(f"== gemello locale: punto labbro {loc}, persona {rep['gemello_locale']['persona']}")
        print(f"== labbro della v18 (cloud): {LABBRO_V18}  -> differenza dal locale (mm): "
              f"{[round((a - b) * 1000, 1) for a, b in zip(LABBRO_V18, loc)]}")
        pers = rep["twin"].get("persona_occhiali")
        if pers:
            print(f"== persona del cloud - persona locale (mm): "
                  f"{[round((a - b) * 1000, 1) for a, b in zip(pers['posizione'], rep['gemello_locale']['persona'])]}")
            lab = pers.get("labbro") or {}
            if lab.get("punta_labbro_mondo"):
                dv = [round((a - b) * 1000, 1) for a, b in zip(lab["punta_labbro_mondo"], LABBRO_V18)]
                print(f"== punta del labbro dallo schema - labbro v18 (mm): {dv}")
    except Exception as e:
        print(f"(gemello locale non letto: {type(e).__name__}: {e})")
    # metodi SDK per gli asset (flusso grafico)
    nomi = []
    for obj, pre in ((cw.assets, "cw.assets."), (getattr(cw.assets, "api", None), "cw.assets.api."),
                     (cw.twins.api, "cw.twins.api.")):
        if obj is None:
            continue
        for n in sorted(dir(obj)):
            if n.startswith("_") or not any(k in n.lower() for k in ("upload", "urdf", "schema", "sync", "create",
                                                                        "patch", "rebuild", "actuator")):
                continue
            if n.endswith(("_with_http_info", "_without_preload_content")):
                continue
            try:
                sig = str(inspect.signature(getattr(obj, n)))[:120]
            except Exception:
                sig = "(...)"
            nomi.append(pre + n + sig)
    rep["metodi_sdk_asset"] = nomi
    print(f"== metodi SDK per asset/schema: {len(nomi)}")
    for n in nomi[:40]:
        print("   " + n)
    OUT.mkdir(exist_ok=True)
    f = OUT / f"verifica_labbro_{time.strftime('%Y%m%d_%H%M%S')}.json"
    f.write_text(json.dumps(rep, indent=1, default=str))
    print(f"== salvato: {f}")
    lab = (rep["twin"].get("persona_occhiali") or {}).get("labbro") or {}
    if lab.get("punta_labbro_mondo"):
        dv = math.dist(lab["punta_labbro_mondo"], LABBRO_V18)
        if dv <= 0.015:
            (OUT / "labbro_cloud.json").write_text(json.dumps({"labbro_cloud_m": lab["punta_labbro_mondo"],
                                                               "fonte": f"schema persona_occhiali {rep['ora']}"}))
            print(f"== labbro_cloud.json scritto (schema, {dv * 1000:.1f} mm dalla v18): CareBot userà questo")
        else:
            print(f"!! la punta dallo schema è a {dv * 1000:.0f} mm dalla v18: NON la uso da sola. Mandami il JSON.")
    else:
        print("== labbro_cloud.json NON scritto: CareBot usa il labbro della v18 (misurato nel cloud a dicembre)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
