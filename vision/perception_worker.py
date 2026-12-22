"""Perception worker (V3): gira in un ALTRO ambiente Python (default ~/cwml_venv),
quello dove YOLOE + MuJoCo funzionano già. Non modifica niente: legge e basta.

Cosa fa:
  1. carica la scena MuJoCo di so101_bere_v4 (robot in HOME);
  2. foto RGB-D dalla camera del tavolo -> YOLOE ("cup") + colore -> bicchieri
     (riusa src/visione.py di so101_bere_v4, senza modificarlo);
  3. converte le posizioni nel sistema della BASE del robot (quello degli agenti);
  4. aggiunge la posizione vera (ground truth) per misurare l'errore in mm,
     e il punto "labbro" della persona (provvisorio: nella V4 arriva da MediaPipe).

Uscita: UNA riga che inizia con "CAREBOT_JSON:" seguita dal JSON.

Uso (lo lancia il Perception Agent; a mano per provarlo):
    ~/cwml_venv/bin/python vision/perception_worker.py --scene-dir ~/so101_bere_v4 --save logs/perception_last.png
    ... --no-yolo   (solo posizioni vere dalla scena: per controllare i calcoli senza YOLOE)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import numpy as np

HOME = np.array([1.0, -1.60, 1.55, 1.00, 0.0])   # come so101_bere_v4/src/ciclo_bere.py
TABLE_Z = 0.72
GLASS_BODIES = {"acqua": "bicchiere_acqua", "succo": "bicchiere_succo",
                "vuoto": "bicchiere_vuoto", "vino": "bicchiere_vino"}
LABEL_EN = {"acqua": "water", "succo": "juice", "vuoto": "empty", "vino": "wine"}


def to_base(T_world_base: np.ndarray, p_world) -> list[float]:
    p = np.asarray(p_world, float)
    q = T_world_base[:3, :3].T @ (p - T_world_base[:3, 3])
    return [round(float(v), 4) for v in q]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scene-dir", default="~/so101_bere_v4")
    ap.add_argument("--camera", default="cam_tavolo")
    ap.add_argument("--save", default="")
    ap.add_argument("--no-yolo", action="store_true")
    args = ap.parse_args()

    t0 = time.time()
    scene_dir = os.path.expanduser(args.scene_dir)
    xml = os.path.join(scene_dir, "scena", "scena_so101.xml")
    if not os.path.exists(xml):
        print("CAREBOT_JSON:" + json.dumps({"ok": False, "error": f"scena non trovata: {xml}"}))
        return 1

    import mujoco
    m = mujoco.MjModel.from_xml_path(xml)
    d = mujoco.MjData(m)
    d.qpos[:5] = HOME; d.ctrl[:5] = HOME; d.qpos[5] = d.ctrl[5] = 0.0
    mujoco.mj_forward(m, d)

    b = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "base")
    T = np.eye(4); T[:3, :3] = d.xmat[b].reshape(3, 3); T[:3, 3] = d.xpos[b]

    truth = {}
    for label, body in GLASS_BODIES.items():
        i = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, body)
        if i >= 0:
            truth[label] = d.xpos[i].copy()

    objects = []
    if args.no_yolo:
        for label, p in truth.items():
            objects.append({"label": LABEL_EN[label], "content": label, "confidence": 1.0,
                            "height_m": None, "position_m": to_base(T, [p[0], p[1], TABLE_Z + 0.045]),
                            "error_mm": 0.0})
        source = "mujoco_ground_truth"
    else:
        weights = os.path.join(scene_dir, "yoloe", "yoloe-26s-seg.pt")
        if not os.path.exists(weights):
            print("CAREBOT_JSON:" + json.dumps({"ok": False, "error": f"pesi YOLOE non trovati: {weights}"}))
            return 1
        sys.path.insert(0, os.path.join(scene_dir, "src"))
        import visione  # so101_bere_v4/src/visione.py (YOLOE + colore + profondità)
        save = os.path.abspath(args.save) if args.save else None
        if save:
            os.makedirs(os.path.dirname(save), exist_ok=True)
        found, _ = visione.trova_bicchieri(m, d, TABLE_Z, cam=args.camera, salva=save)
        for o in found:
            xy = np.asarray(o["xy"], float)
            err = None
            if o["cosa"] in truth:
                err = round(float(np.linalg.norm(xy - truth[o["cosa"]][:2])) * 1000, 1)
            objects.append({"label": LABEL_EN.get(o["cosa"], o["cosa"]), "content": o["cosa"],
                            "confidence": round(o["conf"], 3), "height_m": round(o["altezza"], 3),
                            "position_m": to_base(T, [xy[0], xy[1], TABLE_Z + 0.045]),
                            "error_mm": err})
        source = "yoloe+mujoco"

    s = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, "labbro")
    mouth = to_base(T, d.site_xpos[s]) if s >= 0 else None

    out = {"ok": True, "source": source, "camera": args.camera, "frame": "robot_base",
           "objects": objects, "mouth_position_m": mouth, "mouth_source": "mujoco_site_labbro",
           "image": os.path.abspath(args.save) if args.save and not args.no_yolo else None,
           "seconds": round(time.time() - t0, 2)}
    print("CAREBOT_JSON:" + json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
