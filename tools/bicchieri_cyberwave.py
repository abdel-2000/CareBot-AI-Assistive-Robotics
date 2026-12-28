"""V11.9 — due bicchieri di plastica per la scena Cyberwave, come quelli sul tavolo vero:
  - bicchiere_caffe : plastica trasparente + liquido scuro al livello misurato dalla camera (SPILL)
  - bicchiere_vuoto : plastica trasparente, vuoto
Misure del bicchiere STIMATE (altezza 9 cm, diametro 7 cm in alto, 5 cm in basso) finché non misuri il tuo (soluzione B).
Nel cloud: Fixed base ON, collisioni ON (sono ostacoli veri per il braccio). Origine = centro del FONDO (come gli altri).
Il GLB è scritto con z in ALTO: Cyberwave non converte gli assi (visto con il tappetino il 27 dic).

    ~/cwml_venv/bin/python tools/bicchieri_cyberwave.py crea [--caffe 18]       # GLB (gratis, locale)
    ~/cwml_venv/bin/python tools/bicchieri_cyberwave.py carica --ambiente "SO-101 Bere (Copy)"
"""
from __future__ import annotations

import argparse
import json
import math
import struct
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = Path.home() / "BACKUP_CYBERWAVE" / "bicchieri"
H, R_TOP, R_BOT, N = 0.090, 0.035, 0.025, 48          # misure STIMATE (m), segmenti del cerchio
PLASTICA = [0.85, 0.92, 1.0, 0.30]
CAFFE = [0.24, 0.12, 0.05, 0.95]                      # come nel gemello (V11.3)
POSTI = {"bicchiere_caffe": (0.042, -0.181), "bicchiere_vuoto": (0.11, -0.25)}   # iniziali: poi li sposta la camera


def tronco(r0, r1, z0, z1, top=True, bottom=True):
    """tronco di cono (z in alto): vertici, normali, indici"""
    V, Nn, I = [], [], []
    a = np.linspace(0, 2 * np.pi, N, endpoint=False)
    slope = (r0 - r1) / (z1 - z0)
    for k, t in enumerate(a):                          # lato
        c, s = math.cos(t), math.sin(t)
        n = np.array([c, s, slope]) / math.sqrt(1 + slope * slope)
        V += [[r0 * c, r0 * s, z0], [r1 * c, r1 * s, z1]]
        Nn += [n.tolist(), n.tolist()]
    for k in range(N):
        i0, i1, j0, j1 = 2 * k, 2 * k + 1, 2 * ((k + 1) % N), 2 * ((k + 1) % N) + 1
        I += [i0, j0, j1, i0, j1, i1]
    for cap, r, z, nz in ((bottom, r0, z0, -1.0), (top, r1, z1, 1.0)):
        if not cap:
            continue
        c0 = len(V)
        V.append([0, 0, z])
        Nn.append([0, 0, nz])
        for t in a:
            V.append([r * math.cos(t), r * math.sin(t), z])
            Nn.append([0, 0, nz])
        for k in range(N):
            a1, a2 = c0 + 1 + k, c0 + 1 + (k + 1) % N
            I += [c0, a1, a2] if nz > 0 else [c0, a2, a1]
    return np.array(V, np.float32), np.array(Nn, np.float32), np.array(I, np.uint32)


def scrivi_glb(path: Path, parti: list) -> None:
    """parti = [(V, N, I, rgba, nome)] -> un GLB con un materiale per parte (doppia faccia, trasparenza)"""
    bin_, views, acc, prims, mats = b"", [], [], [], []

    def add(data: bytes, target):
        nonlocal bin_
        views.append({"buffer": 0, "byteOffset": len(bin_), "byteLength": len(data), **({"target": target} if target else {})})
        bin_ += data + b"\x00" * ((4 - len(data) % 4) % 4)
        return len(views) - 1

    for V, Nn, I, rgba, nome in parti:
        a0 = len(acc)
        acc.append({"bufferView": add(V.tobytes(), 34962), "componentType": 5126, "count": len(V), "type": "VEC3",
                    "min": V.min(0).tolist(), "max": V.max(0).tolist()})
        acc.append({"bufferView": add(Nn.tobytes(), 34962), "componentType": 5126, "count": len(Nn), "type": "VEC3"})
        acc.append({"bufferView": add(I.tobytes(), 34963), "componentType": 5125, "count": len(I), "type": "SCALAR"})
        mats.append({"name": nome, "doubleSided": True, "alphaMode": "BLEND" if rgba[3] < 1 else "OPAQUE",
                     "pbrMetallicRoughness": {"baseColorFactor": rgba, "metallicFactor": 0.0, "roughnessFactor": 0.3}})
        prims.append({"attributes": {"POSITION": a0, "NORMAL": a0 + 1}, "indices": a0 + 2, "material": len(mats) - 1})
    g = {"asset": {"version": "2.0", "generator": "CareBot bicchieri V11.9"}, "scene": 0,
         "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": path.stem}], "meshes": [{"primitives": prims}],
         "materials": mats, "accessors": acc, "bufferViews": views, "buffers": [{"byteLength": len(bin_)}]}
    js = json.dumps(g, separators=(",", ":")).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(bin_)))
        f.write(struct.pack("<II", len(js), 0x4E4F534A) + js)
        f.write(struct.pack("<II", len(bin_), 0x004E4942) + bin_)


def crea(livello_caffe: float) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    vaso = tronco(R_BOT, R_TOP, 0.0, H, top=False)                    # bicchiere aperto in alto
    zl = 0.002 + max(0.0, min(1.0, livello_caffe / 100.0)) * (H - 0.004)
    rl = R_BOT + (R_TOP - R_BOT) * zl / H
    liquido = tronco(R_BOT - 0.0015, rl - 0.0015, 0.002, zl)          # liquido pieno fino al livello
    scrivi_glb(OUT / "bicchiere_caffe.glb", [(*vaso, PLASTICA, "plastica"), (*liquido, CAFFE, "caffe")])
    scrivi_glb(OUT / "bicchiere_vuoto.glb", [(*vaso, PLASTICA, "plastica")])
    info = {"misure_stimate_m": {"altezza": H, "raggio_alto": R_TOP, "raggio_basso": R_BOT},
            "livello_caffe_pct": livello_caffe, "glb": [str(OUT / "bicchiere_caffe.glb"), str(OUT / "bicchiere_vuoto.glb")]}
    (OUT / "bicchieri_info.json").write_text(json.dumps(info, indent=1))
    print(json.dumps(info, indent=1))
    return info


def carica(ambiente: str) -> None:
    sys.path.insert(0, str(ROOT / "tools"))
    from analisi_cyberwave import _cw
    if "(Copy)" not in ambiente:
        raise SystemExit("solo nella COPIA (es. \"SO-101 Bere (Copy)\")")
    cw = _cw()
    env = str({e.name: e for e in cw.environments.list()}[ambiente].uuid)
    esistenti = {t.name for t in cw.twins.list() if str(t.environment_uuid) == env}
    assets = {getattr(a, "name", ""): a for a in cw.assets.list()}
    for nome in ("bicchiere_caffe", "bicchiere_vuoto"):
        if nome in esistenti:
            print(f"{nome}: c'è già nella scena, non lo aggiungo")
            continue
        an = f"{nome}_carebot"
        a = assets.get(an) or cw.assets.create(name=an, description="CareBot: bicchiere di plastica (misure stimate)")
        data = (OUT / f"{nome}.glb").read_bytes()
        try:
            cw.assets.upload_glb(str(a.uuid), str(OUT / f"{nome}.glb"))
        except Exception:
            cw.assets.api.src_app_api_assets_upload_glb(str(a.uuid), file=(f"{nome}.glb", data))   # SDK 0.7.3
        t = cw.twins.create(str(a.uuid), env)
        x, y = POSTI[nome]
        cw.twins.update(str(t.uuid), name=nome, position_x=x, position_y=y, position_z=0.72,
                        rotation_w=1.0, rotation_x=0.0, rotation_y=0.0, rotation_z=0.0)
        r = cw.twins.get_raw(str(t.uuid)).to_dict()
        print(f"{nome}: twin {t.uuid}  pos {[r.get(k) for k in ('position_x', 'position_y', 'position_z')]}")
    print("\nNell'editor, su bicchiere_caffe e bicchiere_vuoto: Fixed base ON (collisioni LASCIATE accese).")
    print("Poi CareBot V11.9 li sposta dove li vede la camera.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["crea", "carica"])
    ap.add_argument("--caffe", type=float, default=18.0, help="livello del caffè in %% (dalla camera)")
    ap.add_argument("--ambiente", default="SO-101 Bere (Copy)")
    a = ap.parse_args()
    crea(a.caffe) if a.cmd == "crea" else carica(a.ambiente)


if __name__ == "__main__":
    main()
