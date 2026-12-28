"""V11.11 — punta del labbro inferiore DEL CLOUD dalla mesh vera (coll_labbro.stl della persona_occhiali).
GRATIS, SOLA LETTURA (nessuna simulazione, nessun twin modificato):

    ~/cwml_venv/bin/python tools/labbro_mesh_cloud.py

Dalla verifica del 28 dic: la persona del cloud è il twin persona_occhiali in (0.66, 0, 0.385), girato di 180 gradi
(wxyz 0,0,0,1); il labbro è una MESH (meshes/coll_labbro.stl) nel sistema della persona; giunti testa_avanti,
testa_pitch, labbro_x a 0 = nessuno spostamento. Questo script:
  1. scarica lo schema/i file dell'asset della persona (prova i metodi dell'SDK, uno alla volta, solo lettura);
  2. legge coll_labbro.stl, lo porta nel mondo, trova la punta (il punto più verso il robot) e il bordo alto;
  3. confronta con il labbro della v18 e, se combaciano entro 15 mm, scrive ~/BACKUP_CYBERWAVE/labbro_cloud.json;
  4. stampa come si chiamano gli argomenti di create_asset_with_urdf (per il flusso grafico).
"""
from __future__ import annotations

import inspect
import io
import json
import math
import os
import re
import struct
import sys
import time
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = Path.home() / "BACKUP_CYBERWAVE"
LABBRO_V18 = np.array([0.4965542507532735, 0.0, 1.018])


def _stl(data: bytes) -> np.ndarray:
    if data[:5].lower() == b"solid" and b"facet" in data[:400]:
        v = re.findall(rb"vertex\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)", data)
        return np.array(v, float)
    n = struct.unpack("<I", data[80:84])[0]
    a = np.frombuffer(data[84:84 + 50 * n], dtype=np.dtype([("n", "<3f4"), ("v", "<9f4"), ("a", "<u2")]))
    return a["v"].reshape(-1, 3).astype(float)


def _q2m(w, x, y, z):
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                     [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                     [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])


def _bytes(x):
    """risposta dell'SDK -> bytes (zip, stl o json), qualunque forma abbia"""
    if x is None:
        return None
    if isinstance(x, (bytes, bytearray)):
        return bytes(x)
    if isinstance(x, str):
        p = Path(x)
        if len(x) < 400 and p.exists():
            return p.read_bytes()
        return x.encode()
    for k in ("data", "content"):
        if hasattr(x, k):
            try:
                return _bytes(getattr(x, k))
            except Exception:
                pass
    if hasattr(x, "read"):
        return x.read()
    try:
        return json.dumps(x.to_dict() if hasattr(x, "to_dict") else x, default=str).encode()
    except Exception:
        return None


def _firma(fn) -> str:
    """argomenti veri di un metodo generato (i wrapper mostrano solo *args, **kwargs)"""
    f = inspect.unwrap(fn)
    try:
        src = inspect.getsource(f)
        m = re.search(r"def \w+\((.*?)\)\s*->", src, re.S)
        return re.sub(r"\s+", " ", m.group(1))[:900] if m else src[:600]
    except Exception:
        pass
    try:                                                      # cerca nel file del modulo generato
        mod = sys.modules[type(getattr(fn, "__self__", fn)).__module__]
        src = Path(mod.__file__).read_text()
        m = re.search(r"def " + fn.__name__ + r"\((.*?)\)\s*->", src, re.S)
        return re.sub(r"\s+", " ", m.group(1))[:900] if m else "?"
    except Exception as e:
        return f"? ({type(e).__name__})"


def main() -> int:
    os.environ["CYBERWAVE_API_KEY"] = Path("~/.config/cyberwave/api_key").expanduser().read_text().strip()
    from cyberwave import Cyberwave
    cw = Cyberwave()
    cfg = json.loads((ROOT / "config" / "carebot_v10.json").read_text())
    env_name = cfg.get("cyberwave", {}).get("ambiente", "SO-101 Bere (Copy)")
    env = {e.name: e for e in cw.environments.list()}[env_name]
    T = {t.name: t for t in cw.twins.list() if str(t.environment_uuid) == str(env.uuid)}
    raw = cw.twins.get_raw(str(T["persona_occhiali"].uuid)).to_dict()
    asset = str(raw.get("asset_uuid") or raw.get("asset_id") or (raw.get("asset") or {}).get("uuid") or "")
    pos = np.array([float(raw.get(f"position_{a}") or 0.0) for a in "xyz"])
    rot = [float(raw.get(f"rotation_{a}") if raw.get(f"rotation_{a}") is not None else (1.0 if a == "w" else 0.0))
           for a in "wxyz"]
    print(f"== persona_occhiali: asset {asset}, posizione {pos.tolist()}, rotazione wxyz {rot}")
    api = cw.assets.api
    print("== argomenti dei metodi (per il flusso grafico):")
    for n in ("src_app_api_assets_create_asset_with_urdf", "src_app_api_assets_download_asset_schema",
              "src_app_api_assets_create_asset"):
        if hasattr(api, n):
            print(f"   {n}({_firma(getattr(api, n))})")
    print(f"   cw.twins.create{inspect.signature(cw.twins.create)}")
    try:
        from cyberwave.rest.models.asset_create_with_urdf_schema import AssetCreateWithURDFSchema as S
        print("   AssetCreateWithURDFSchema: " + ", ".join(f"{k}{'' if f.is_required() else '?'}: {f.annotation}"
                                                         for k, f in S.model_fields.items())[:900])
    except Exception as e:
        print(f"   (AssetCreateWithURDFSchema: {type(e).__name__})")
    # 1. file dell'asset
    stl, fonte = None, ""
    ZIP = [None]
    def _zip_asset():                                         # V2: il pacchetto URDF dell'asset (main.zip)
        import urllib.request
        a = cw.assets.get(asset)
        a = a.to_dict() if hasattr(a, "to_dict") else dict(a)
        url = a.get("zip_file")
        print(f"   zip dell'asset: {re.sub(r'[?].*', '', str(url))}")
        return urllib.request.urlopen(url, timeout=60).read()
    tentativi = [("zip_asset", _zip_asset),
                 ("download_asset_schema", lambda: api.src_app_api_assets_download_asset_schema(asset)),
                 ("assets.get", lambda: cw.assets.get(asset))]
    OUT.mkdir(exist_ok=True)
    for nome, f in tentativi:
        try:
            r = f()
        except Exception as e:
            print(f"   {nome}: {type(e).__name__}: {str(e)[:160]}")
            continue
        b = _bytes(r)
        print(f"   {nome}: {type(r).__name__}, {0 if b is None else len(b)} byte")
        if not b:
            continue
        (OUT / f"persona_asset_{nome.split('(')[0]}.bin").write_bytes(b)
        if b[:2] == b"PK":
            z = zipfile.ZipFile(io.BytesIO(b))
            nomi = z.namelist()
            print(f"     zip con {len(nomi)} file, es. {nomi[:6]}")
            k = next((n for n in nomi if n.endswith("coll_labbro.stl")), None)
            if k:
                stl, fonte = z.read(k), f"{nome}:{k}"
                ZIP[0] = z
                break
        else:
            urls = re.findall(rb"https?://[^\"' ]+coll_labbro\.stl[^\"' ]*", b)
            if urls:
                print(f"     trovato l'indirizzo della mesh del labbro: provo a scaricarlo")
                try:
                    import urllib.request
                    stl, fonte = urllib.request.urlopen(urls[0].decode(), timeout=30).read(), f"{nome}:url"
                    break
                except Exception as e:
                    print(f"     (download: {type(e).__name__}: {e})")
    if stl is None:
        print("!! mesh coll_labbro.stl NON ottenuta: CareBot resta sul labbro della v18. I file salvati in "
              f"{OUT} (persona_asset_*.bin) mi dicono come arrivarci: mandami l'output.")
        return 1
    V = _stl(stl)
    W = (_q2m(*rot) @ V.T).T + pos
    lo, hi = W.min(0), W.max(0)
    to_robot = np.array([-1.0, 0.0, 0.0])                    # la persona guarda verso -x del mondo
    front = W[np.argmax(W @ to_robot)]
    top_front = W[(W[:, 2] > hi[2] - 0.003)]
    tip = top_front[np.argmax(top_front @ to_robot)] if len(top_front) else front
    print(f"== mesh del labbro ({fonte}): {len(V)} vertici; nel mondo x {lo[0]:.4f}..{hi[0]:.4f}, "
          f"y {lo[1]:.4f}..{hi[1]:.4f}, z {lo[2]:.4f}..{hi[2]:.4f}")
    print(f"   punto più verso il robot: {np.round(front, 4).tolist()}; spigolo alto davanti: {np.round(tip, 4).tolist()}")
    # profilo del VISO (mesh grafiche della faccia "mezza", quella dei sorsi): per ogni altezza il punto più avanti
    prof = []
    if ZIP[0] is not None:
        P = []
        for n in ZIP[0].namelist():
            if re.search(r"viso_mezza.*[.]stl$", n):
                P.append(_stl(ZIP[0].read(n)))
        if P:
            Wf = (_q2m(*rot) @ np.vstack(P).T).T + pos
            Wf = Wf[np.abs(Wf[:, 1]) < 0.008]                    # striscia centrale della faccia (y +-8 mm)
            print("   profilo del viso (faccia 'mezza', y +-8 mm): altezza z -> punto più avanti x")
            for zc in np.arange(0.970, 1.051, 0.004):
                sel = Wf[np.abs(Wf[:, 2] - zc) < 0.002]
                if len(sel):
                    x = float(sel[:, 0].min())
                    prof.append([round(float(zc), 3), round(x, 4)])
                    print(f"     z {zc:.3f}: x {x:.4f}" + ("   <- labbro v18" if abs(zc - LABBRO_V18[2]) < 0.002 else ""))
    d = (tip - LABBRO_V18) * 1000
    print(f"   spigolo alto - labbro v18 (mm): {np.round(d, 1).tolist()}  (distanza {np.linalg.norm(d):.1f} mm)")
    rep = {"ora": time.strftime("%Y-%m-%d %H:%M:%S"), "fonte": fonte, "bbox_mondo": [lo.tolist(), hi.tolist()],
           "punto_davanti": front.tolist(), "profilo_viso_z_x": prof, "spigolo_alto_davanti": tip.tolist(), "v18": LABBRO_V18.tolist()}
    (OUT / f"labbro_mesh_{time.strftime('%Y%m%d_%H%M%S')}.json").write_text(json.dumps(rep, indent=1))
    if np.linalg.norm(d) <= 15:
        (OUT / "labbro_cloud.json").write_text(json.dumps({"labbro_cloud_m": [round(float(v), 4) for v in tip],
                                                           "fonte": f"mesh coll_labbro.stl {rep['ora']}"}))
        print("== labbro_cloud.json scritto: CareBot V11.11 userà la punta della mesh")
    else:
        print("!! troppo lontano dalla v18: NON scritto. Mandami l'output prima di bere nel cloud.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
