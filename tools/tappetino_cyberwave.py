"""V11.8 — "tappetino" per la scena Cyberwave: zone verde/rossa, contorni, griglia gialla, 4 marker ArUco e legenda,
disegnati come nella finestra della camera UGREEN v3.4, con gli STESSI dati:
  - zona_raggiungibile.json (la stessa mappa della camera e del gemello),
  - trasformazione tavolo->base di config/carebot_v10.json (SIMULATA),
  - posa della base del SO-101 nel modello di CareBot (stesso mondo della scena "SO-101 Bere").
È SOLO GRAFICA: un piano sottile con un'immagine. Nel cloud va messo con "Fixed base" e "Disable collision".

    ~/cwml_venv/bin/python tools/tappetino_cyberwave.py crea                  # immagine + GLB (gratis, locale)
    ~/cwml_venv/bin/python tools/tappetino_cyberwave.py carica --ambiente "SO-101 Bere (Copy)"
        # crea l'asset, carica il GLB e prova ad aggiungere il twin nella COPIA (gratis, nessuna simulazione)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import struct
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = Path.home() / "BACKUP_CYBERWAVE" / "tappetino"
PX_CM = 20                                     # risoluzione dell'immagine: 20 pixel per cm
X0, X1, Y0, Y1 = -5.0, 41.0, -12.0, 29.0       # area del tappetino in coordinate del TAVOLO (cm)
Z_SOPRA_TAVOLO = 0.0015                        # 1,5 mm sopra il piano (solo grafica)
GREEN, RED, YELLOW = (90, 200, 60), (230, 60, 60), (255, 220, 40)      # RGB come la camera
ZONE_ALPHA = 0.28


def _aruco(k: int) -> np.ndarray:
    from backends.mujoco_backend import _ARUCO_4X4
    bits = np.array([[255 if c == "1" else 0 for c in r] for r in _ARUCO_4X4[k]], np.uint8)
    return bits


def disegna(zone: dict, W: float, D: float, pose: dict | None = None) -> np.ndarray:
    import cv2
    w, h = int((X1 - X0) * PX_CM), int((Y1 - Y0) * PX_CM)
    img = np.zeros((h, w, 4), np.uint8)                              # RGBA trasparente
    P = lambda X, Y: (int(round((X - X0) * PX_CM)), int(round((Y1 - Y) * PX_CM)))   # riga 0 = lato lontano (+Y)
    step = float(zone.get("passo_cm", 2.0))
    cells = {(round(c[0], 3), round(c[1], 3)): bool(c[2]) for c in zone["celle"]}
    layer = np.zeros_like(img)
    for (X, Y), ok in cells.items():                                 # celle (centrate sul punto della mappa)
        a, b = P(X - step / 2, Y + step / 2), P(X + step / 2, Y - step / 2)
        cv2.rectangle(layer, a, b, (*(GREEN if ok else RED), 255), -1)
    m = layer[..., 3] > 0
    img[m, :3] = layer[m, :3]
    img[m, 3] = int(255 * ZONE_ALPHA)
    for want in (False, True):                                       # contorni: rosso sotto, verde sopra
        for (X, Y), ok in cells.items():
            if ok != want:
                continue
            for dX, dY in ((step, 0), (-step, 0), (0, step), (0, -step)):
                nb = cells.get((round(X + dX, 3), round(Y + dY, 3)))
                if nb is None or nb != ok:
                    if dX:
                        xe = X + dX / 2
                        a, b = P(xe, Y - step / 2), P(xe, Y + step / 2)
                    else:
                        ye = Y + dY / 2
                        a, b = P(X - step / 2, ye), P(X + step / 2, ye)
                    cv2.line(img, a, b, (*(GREEN if ok else RED), 255), 3, cv2.LINE_AA)
    for X in np.arange(0, W + 1e-6, 5.0):                            # griglia gialla ogni 5 cm
        cv2.line(img, P(X, 0), P(X, D), (*YELLOW, 150), 2, cv2.LINE_AA)
    for Y in np.arange(0, D + 1e-6, 5.0):
        cv2.line(img, P(0, Y), P(W, Y), (*YELLOW, 150), 2, cv2.LINE_AA)
    cv2.rectangle(img, P(0, D), P(W, 0), (*YELLOW, 255), 4, cv2.LINE_AA)
    s = 6.0                                                          # marker: 6 cm con bordo bianco, ID 0..3
    for k, (X, Y) in enumerate(((0, 0), (W, 0), (0, D), (W, D))):
        a, b = P(X - s / 2, Y + s / 2), P(X + s / 2, Y - s / 2)
        cv2.rectangle(img, a, b, (255, 255, 255, 255), -1)
        bits = _aruco(k)
        inner = int(round(s * PX_CM * 6 / 8))                        # 6 celle su 8 (bordo bianco di 1 cella)
        tile = cv2.resize(bits, (inner, inner), interpolation=cv2.INTER_NEAREST)
        x0 = a[0] + (b[0] - a[0] - inner) // 2
        y0 = a[1] + (b[1] - a[1] - inner) // 2
        img[y0:y0 + inner, x0:x0 + inner, :3] = tile[..., None]
        img[y0:y0 + inner, x0:x0 + inner, 3] = 255
        cv2.putText(img, f"ID{k}", (a[0], b[1] + 34), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255, 255), 2, cv2.LINE_AA)
    lx, ly = 4.5, 21.0                                               # legenda in inglese: zona rossa, lontana dai bicchieri
    cv2.rectangle(img, P(lx - 1, ly + 1.6), P(lx + 21, ly - 6.4), (20, 20, 20, 210), -1)
    for i, (txt, col) in enumerate((("Reachable", GREEN), ("Out of reach", RED))):
        yy = ly - 2.2 * i
        cv2.rectangle(img, P(lx, yy + 0.7), P(lx + 1.4, yy - 0.7), (*col, 255), -1)
        cv2.putText(img, txt, P(lx + 2.2, yy - 0.55), cv2.FONT_HERSHEY_SIMPLEX, 0.95, (255, 255, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(img, "Robot base: SIMULATED", P(lx, ly - 5.4), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (220, 220, 220, 255), 2, cv2.LINE_AA)
    if pose and pose.get("tavolo_xy"):                               # niente grafica fuori dal piano del tavolo del cloud
        (tx0, tx1), (ty0, ty1) = pose["tavolo_xy"]
        yaw = math.radians(pose["yaw_deg"])
        Xs = X0 + (np.arange(w) + 0.5) / PX_CM
        Ys = Y1 - (np.arange(h) + 0.5) / PX_CM
        XX, YY = np.meshgrid((Xs - X0) / 100.0, (Ys - Y0) / 100.0)
        wx = pose["x"] + math.cos(yaw) * XX - math.sin(yaw) * YY
        wy = pose["y"] + math.sin(yaw) * XX + math.cos(yaw) * YY
        out = (wx < tx0) | (wx > tx1) | (wy < ty0) | (wy > ty1)
        img[out, 3] = 0
        pose["pixel_fuori_tavolo"] = int(out.sum())
    return img


def scrivi_glb(path: Path, png: bytes, w_m: float, h_m: float) -> None:
    """GLB minimo: un rettangolo con la texture. Nel glTF l'alto è +Y: il piano sta in XZ (normale +Y).
    Asse X del tavolo = +X; asse Y del tavolo = -Z (così, convertito in Z-alto, diventa +Y)."""
    pos = np.array([[0, 0, 0], [w_m, 0, 0], [w_m, 0, -h_m], [0, 0, -h_m]], np.float32)
    nor = np.array([[0, 1, 0]] * 4, np.float32)
    uv = np.array([[0, 1], [1, 1], [1, 0], [0, 0]], np.float32)       # riga 0 dell'immagine = lato lontano (+Y)
    idx = np.array([0, 1, 2, 0, 2, 3], np.uint16)
    chunks = [pos.tobytes(), nor.tobytes(), uv.tobytes(), idx.tobytes() + b"\x00\x00", png]
    offs, bin_ = [], b""
    for c in chunks:
        offs.append(len(bin_))
        bin_ += c + b"\x00" * ((4 - len(c) % 4) % 4)
    views = [{"buffer": 0, "byteOffset": offs[0], "byteLength": 48, "target": 34962},
             {"buffer": 0, "byteOffset": offs[1], "byteLength": 48, "target": 34962},
             {"buffer": 0, "byteOffset": offs[2], "byteLength": 32, "target": 34962},
             {"buffer": 0, "byteOffset": offs[3], "byteLength": 12, "target": 34963},
             {"buffer": 0, "byteOffset": offs[4], "byteLength": len(png)}]
    g = {"asset": {"version": "2.0", "generator": "CareBot tappetino V11.8"},
         "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": "tappetino_zona"}],
         "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2}, "indices": 3, "material": 0}]}],
         "materials": [{"name": "zona", "doubleSided": True, "alphaMode": "BLEND",
                        "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicFactor": 0.0, "roughnessFactor": 1.0}}],
         "textures": [{"source": 0, "sampler": 0}], "samplers": [{"magFilter": 9729, "minFilter": 9729}],
         "images": [{"bufferView": 4, "mimeType": "image/png"}],
         "accessors": [{"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3",
                        "min": pos.min(0).tolist(), "max": pos.max(0).tolist()},
                       {"bufferView": 1, "componentType": 5126, "count": 4, "type": "VEC3"},
                       {"bufferView": 2, "componentType": 5126, "count": 4, "type": "VEC2"},
                       {"bufferView": 3, "componentType": 5123, "count": 6, "type": "SCALAR"}],
         "buffers": [{"byteLength": len(bin_)}], "bufferViews": views}
    js = json.dumps(g, separators=(",", ":")).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(bin_)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, total))
        f.write(struct.pack("<II", len(js), 0x4E4F534A) + js)
        f.write(struct.pack("<II", len(bin_), 0x004E4942) + bin_)


def posa_nel_mondo(cfg: dict) -> dict:
    """dove va l'angolo (X0, Y0) del tappetino nel mondo della scena, e la rotazione attorno a z"""
    import mujoco
    from vision.table_to_base import TableToBase
    t2b = TableToBase(cfg["ugreen"]["tavolo_to_base"])
    xml = os.path.expanduser(os.environ.get("CAREBOT_SCENE_XML") or cfg["motion"]["scene_xml"])
    m = mujoco.MjModel.from_xml_path(xml)
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    b = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "base")
    R, t = d.xmat[b].reshape(3, 3), d.xpos[b]
    Wd = lambda X, Y: R @ np.array(t2b.to_base_plane(X, Y)) + t
    o, ex = Wd(X0, Y0), Wd(X0 + 10, Y0)
    yaw = math.atan2(ex[1] - o[1], ex[0] - o[0])
    tb = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "bicchiere_acqua")
    z_tavolo = float(d.xpos[tb][2]) if tb >= 0 else 0.72          # origine dei bicchieri = piano del tavolo
    tav = None                                                       # piano del tavolo: box sottile e grande
    for g in range(m.ngeom):
        sz = m.geom_size[g]
        if m.geom_type[g] == mujoco.mjtGeom.mjGEOM_BOX and sz[2] < 0.03 and sz[0] > 0.15 and sz[1] > 0.15 \
                and abs(d.geom_xpos[g][2] + sz[2] - z_tavolo) < 0.03:
            c = d.geom_xpos[g]
            tav = [[float(c[0] - sz[0]), float(c[0] + sz[0])], [float(c[1] - sz[1]), float(c[1] + sz[1])]]
    return {"x": round(float(o[0]), 4), "y": round(float(o[1]), 4), "z": round(z_tavolo + Z_SOPRA_TAVOLO, 4),
            "yaw_deg": round(math.degrees(yaw), 2), "scena": xml, "tavolo_xy": tav,
            "quat_wxyz": [round(math.cos(yaw / 2), 6), 0.0, 0.0, round(math.sin(yaw / 2), 6)]}


def crea() -> dict:
    import cv2
    cfg = json.loads((ROOT / "config" / "carebot_v10.json").read_text())
    zp = Path(cfg.get("ugreen", {}).get("zona_file", "zona_raggiungibile.json")).expanduser()
    zp = zp if zp.is_absolute() else ROOT / zp
    zone = json.loads(zp.read_text())
    W, D = (float(v) for v in zone.get("misure_cm", [35.0, 24.0])[:2])
    pose = posa_nel_mondo(cfg)
    img = disegna(zone, W, D, pose)
    OUT.mkdir(parents=True, exist_ok=True)
    png_path = OUT / "tappetino_zona.png"
    cv2.imwrite(str(png_path), cv2.cvtColor(img, cv2.COLOR_RGBA2BGRA))
    png = png_path.read_bytes()
    glb = OUT / "tappetino_zona.glb"
    scrivi_glb(glb, png, (X1 - X0) / 100.0, (Y1 - Y0) / 100.0)
    info = {"glb": str(glb), "png": str(png_path), "zona": str(zp), "celle_verdi": sum(1 for c in zone["celle"] if c[2]),
            "misure_tavolo_cm": [W, D], "area_cm": [X0, X1, Y0, Y1], "posa_mondo": pose}
    (OUT / "tappetino_info.json").write_text(json.dumps(info, indent=1))
    print(json.dumps(info, indent=1))
    # controllo: OpenCV deve leggere i 4 marker (ID e angoli giusti) dall'immagine vista dall'alto
    gray = cv2.cvtColor(img[..., :3], cv2.COLOR_RGB2GRAY)
    gray[img[..., 3] == 0] = 128
    try:
        det = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50))
        corners, ids, _ = det.detectMarkers(gray)
        found = {} if ids is None else {int(i): [round((c[0][:, 0].mean() / PX_CM) + X0, 1),
                                                   round(Y1 - (c[0][:, 1].mean() / PX_CM), 1)] for c, i in zip(corners, ids.ravel())}
        print(f"controllo ArUco sull'immagine: {found}  (attesi 0:(0,0) 1:({W:.0f},0) 2:(0,{D:.0f}) 3:({W:.0f},{D:.0f}))")
        info["aruco_letti"] = found
    except Exception as e:
        print(f"(controllo ArUco non fatto: {e})")
    return info


def carica(ambiente: str, forza: bool) -> None:
    sys.path.insert(0, str(ROOT / "tools"))
    from analisi_cyberwave import _cw
    if "(Copy)" not in ambiente and not forza:
        raise SystemExit("per sicurezza il tappetino si mette solo nella COPIA (es. \"SO-101 Bere (Copy)\"); --forza per altro")
    info = json.loads((OUT / "tappetino_info.json").read_text())
    pose = info["posa_mondo"]
    cw = _cw()
    envs = {e.name: e for e in cw.environments.list()}
    if ambiente not in envs:
        raise SystemExit(f'ambiente "{ambiente}" non trovato: {sorted(envs)}')
    env = str(envs[ambiente].uuid)
    if any(t.name == "tappetino_zona" for t in cw.twins.list() if str(t.environment_uuid) == env):
        raise SystemExit("in questo ambiente c'è già un twin 'tappetino_zona': non ne aggiungo un altro")
    old = [x for x in cw.assets.list() if getattr(x, "name", "") == "tappetino_zona_carebot"]
    if old:                                                          # creato al tentativo precedente: lo riuso
        a = old[0]
        print(f"asset già esistente, lo riuso: {a.uuid}")
    else:
        a = cw.assets.create(name="tappetino_zona_carebot", description="CareBot: zone, griglia, marker (solo grafica)")
        print(f"asset creato: {a.uuid}")
    data = Path(info["glb"]).read_bytes()
    try:
        cw.assets.upload_glb(str(a.uuid), info["glb"])
    except Exception as e:
        # SDK 0.7.3: upload_glb passa il file aperto, ma l'API generata vuole bytes o (nome, bytes) -> chiamata diretta
        print(f"(upload_glb dell'SDK non va: {type(e).__name__}; uso l'API con (nome, bytes))")
        cw.assets.api.src_app_api_assets_upload_glb(str(a.uuid), file=("tappetino_zona.glb", data))
    print(f"GLB caricato ({len(data) // 1024} KB)")
    try:
        t = cw.twins.create(str(a.uuid), env)
        tu = str(t.uuid)
        cw.twins.update(tu, name="tappetino_zona", position_x=pose["x"], position_y=pose["y"], position_z=pose["z"],
                        rotation_w=pose["quat_wxyz"][0], rotation_x=0.0, rotation_y=0.0, rotation_z=pose["quat_wxyz"][3])
        r = cw.twins.get_raw(tu).to_dict()
        print(f"twin aggiunto: {tu}  pos {[r.get(k) for k in ('position_x', 'position_y', 'position_z')]}  "
              f"rot {[r.get(k) for k in ('rotation_w', 'rotation_x', 'rotation_y', 'rotation_z')]}")
    except Exception as e:
        print(f"twin NON aggiunto da codice ({type(e).__name__}: {str(e)[:200]}).\n"
              f"Aggiungilo dall'editor: + -> cerca 'tappetino_zona_carebot'; posizione x={pose['x']} y={pose['y']} "
              f"z={pose['z']}, rotazione yaw={pose['yaw_deg']} gradi")
    print("\nADESSO nell'editor della COPIA, sul twin tappetino_zona: attiva 'Fixed base' e 'Disable collision'.")


def _quat_tappetino(yaw_deg: float) -> list:
    """Cyberwave legge il GLB SENZA convertire l'asse alto (visto il 27 dic: tappetino in piedi).
    Il piano del GLB sta in XZ con l'asse Y del tavolo = -Z: serve +90 gradi attorno a X, poi lo yaw del tavolo."""
    y = math.radians(yaw_deg) / 2
    qz = (math.cos(y), 0.0, 0.0, math.sin(y))
    qx = (math.cos(math.pi / 4), math.sin(math.pi / 4), 0.0, 0.0)
    w1, x1, y1, z1 = qz
    w2, x2, y2, z2 = qx
    return [round(w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2, 6), round(w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2, 6),
            round(w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2, 6), round(w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2, 6)]


def sistema(ambiente: str, applica: bool) -> None:
    """tiene UN solo twin tappetino_zona (il più recente), cancella gli altri, lo mette sdraiato al posto giusto"""
    sys.path.insert(0, str(ROOT / "tools"))
    from analisi_cyberwave import _cw
    if "(Copy)" not in ambiente:
        raise SystemExit("solo nella COPIA")
    pose = json.loads((OUT / "tappetino_info.json").read_text())["posa_mondo"]
    cw = _cw()
    env = str({e.name: e for e in cw.environments.list()}[ambiente].uuid)
    tw = [t for t in cw.twins.list() if str(t.environment_uuid) == env and t.name == "tappetino_zona"]
    raws = sorted(((cw.twins.get_raw(str(t.uuid)).to_dict(), t) for t in tw), key=lambda rt: str(rt[0].get("created_at")))
    for r, t in raws:
        print(f"   tappetino_zona {t.uuid}  creato {r.get('created_at')}  asset {r.get('asset_uuid')}  "
              f"pos {[r.get(k) for k in ('position_x', 'position_y', 'position_z')]}")
    if not raws:
        raise SystemExit("nessun twin tappetino_zona nella copia")
    keep = raws[-1][1]
    q = _quat_tappetino(pose["yaw_deg"])
    print(f"tengo {keep.uuid}; cancello {[str(t.uuid) for _, t in raws[:-1]]}; rotazione {q}, posizione "
          f"{pose['x']}, {pose['y']}, {pose['z']}")
    if not applica:
        print("(niente modificato: aggiungi --applica)")
        return
    for _, t in raws[:-1]:
        cw.twins.delete(str(t.uuid))
        print(f"   cancellato {t.uuid}")
    cw.twins.update(str(keep.uuid), position_x=pose["x"], position_y=pose["y"], position_z=pose["z"],
                    rotation_w=q[0], rotation_x=q[1], rotation_y=q[2], rotation_z=q[3])
    r = cw.twins.get_raw(str(keep.uuid)).to_dict()
    print(f"   sistemato: pos {[r.get(k) for k in ('position_x', 'position_y', 'position_z')]}  "
          f"rot {[r.get(k) for k in ('rotation_w', 'rotation_x', 'rotation_y', 'rotation_z')]}")
    print("Ricarica l'editor (F5). Sul twin: Fixed base + Disable collision.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["crea", "carica", "sistema"])
    ap.add_argument("--applica", action="store_true")
    ap.add_argument("--ambiente", default="SO-101 Bere (Copy)")
    ap.add_argument("--forza", action="store_true")
    a = ap.parse_args()
    if a.cmd == "crea":
        crea()
    elif a.cmd == "sistema":
        sistema(a.ambiente, a.applica)
    else:
        carica(a.ambiente, a.forza)


if __name__ == "__main__":
    main()
