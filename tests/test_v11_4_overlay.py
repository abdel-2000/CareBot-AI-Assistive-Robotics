"""V11.4: il disegno nel gemello usa la STESSA mappa e la STESSA trasformazione della camera."""
import json, pathlib
from vision.twin_overlay import build, load_zone, in_zone
from vision.table_to_base import TableToBase

ROOT = pathlib.Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT / "config" / "carebot_v10.json").read_text())


def _t2b():
    return TableToBase(CFG["ugreen"]["tavolo_to_base"])


def test_zona_uguale_alla_camera():
    z = load_zone(ROOT / "zona_raggiungibile.json")
    ov = build(_t2b(), [35.0, 24.0], z, [])
    assert len(ov["cells"]) == len(z["celle"])
    assert sum(c["ok"] for c in ov["cells"]) == sum(c[2] for c in z["celle"])


def test_etichette_dai_dati_camera():
    z = load_zone(ROOT / "zona_raggiungibile.json")
    cups = [{"id": 3, "contenuto": "liquido_trasparente", "livello": 58, "X_cm": 15.1, "Y_cm": 6.2, "in_zona": True},
            {"id": 1, "contenuto": "liquido_scuro", "livello": 18, "X_cm": 5.5, "Y_cm": 18.1, "in_zona": False}]
    ov = build(_t2b(), [35.0, 24.0], z, cups)
    testi = [" ".join(t for t, _ in l["lines"]) for l in ov["labels"]]
    assert any("#3" in t and "Level 58%" in t and "Reachable" in t for t in testi)
    assert any("#1" in t and "Out of reach" in t for t in testi)
    assert len({l["h_m"] for l in ov["labels"]}) == 2        # altezze diverse: niente sovrapposizioni
    # posizione = stessa trasformazione tavolo->base
    p = _t2b().to_base_plane(15.1, 6.2)
    assert any(abs(l["p"][0] - p[0]) < 1e-9 and abs(l["p"][1] - p[1]) < 1e-9 for l in ov["labels"])


def test_legenda_e_camera_approssimata():
    ov = build(_t2b(), [35.0, 24.0], None, [])
    assert [l["text"] for l in ov["legend"]] == ["Reachable", "Out of reach", "Robot base: SIMULATED"]
    assert "approx" in ov["camera"]["note"].lower()
