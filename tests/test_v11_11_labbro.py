"""V11.11: labbro del cloud, flusso grafico (URDF)."""
import json

from backends import cyberwave_backend as cb


def test_labbro_cloud_ordine(tmp_path, monkeypatch):
    monkeypatch.setattr(cb, "FILE_LABBRO", tmp_path / "labbro_cloud.json")
    p, f = cb.labbro_cloud({})
    assert p == list(cb.LABBRO_CLOUD_V18) and "v18" in f
    (tmp_path / "labbro_cloud.json").write_text(json.dumps({"labbro_cloud_m": [0.5, 0.0, 1.02], "fonte": "schema"}))
    p, f = cb.labbro_cloud({})
    assert p == [0.5, 0.0, 1.02] and "schema" in f
    p, f = cb.labbro_cloud({"labbro_cloud_m": [0.49, 0.0, 1.01]})
    assert p == [0.49, 0.0, 1.01] and "config" in f


def test_v18_piu_alto_del_locale():
    locale = (0.4949542511519807, 0.0, 1.0046497611485303)
    dz = cb.LABBRO_CLOUD_V18[2] - locale[2]
    assert 0.010 < dz < 0.016            # 13,4 mm: il motivo del bordo sotto il labbro nel cloud


def test_urdf_flusso_senza_collisioni():
    from tools.flusso_bocca_cyberwave import URDF, GIUNTO
    assert "<collision" not in URDF and GIUNTO in URDF and 'lower="-0.06" upper="0.0"' in URDF
