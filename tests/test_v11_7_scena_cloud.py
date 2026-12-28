"""V11.7: i bicchieri della camera spostano i twin della scena Cyberwave (cloud FINTO, gratis)."""
import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

mujoco = pytest.importorskip("mujoco")
if not os.path.exists(os.path.expanduser(os.environ.get("CAREBOT_SCENE_XML", "~/so101_bere_v7/scena/scena_so101.xml"))):
    pytest.skip("scena MuJoCo non presente", allow_module_level=True)


def _setup(cups_xy):
    from prova_cloud_finto import FakeCloud, _Schema
    from backends.cyberwave_link import CloudLink
    from carebot import load_config, make_backend
    from motion.kinematics import HOME
    from vision.cups_udp import CupsUDPListener
    from vision.finto_ugreen import BASE
    from vision.live_twin import LiveTwin
    from vision.table_to_base import TableToBase
    cfg = load_config()
    fc = FakeCloud(list(HOME) + [1.0])
    cfg["_cloud_link"] = CloudLink(fc, _Schema, home6=list(HOME) + [1.0], log=lambda *a: None)
    be = make_backend("cyberwave", False, cfg)
    cups = copy.deepcopy(BASE)
    for c, (x, y) in zip(cups, cups_xy):
        c.update(X_cm=x, Y_cm=y)
    lst = CupsUDPListener(clock=lambda: 0.0)
    lst.feed({"tipo_messaggio": "carebot_bicchieri", "versione": 3, "t": 0, "fotogramma": 1,
              "calibrazione": {"stato": "ok", "marker_visti": [0, 1, 2, 3], "valida_per_movimento": True,
                               "misure_cm": [35.0, 24.0]}, "bicchieri": cups})
    logs = []
    live = LiveTwin(lst, TableToBase(cfg["ugreen"]["tavolo_to_base"]), be, log=logs.append)
    return fc, be, live, logs, cups


def test_bicchieri_della_camera_spostano_la_scena():
    fc, be, live, logs, cups = _setup([(5.5, 18.1), (16.1, 14.7), (15.1, 6.2)])
    assert live.step()
    w = next(c for c in cups if c["contenuto"] == "liquido_trasparente")
    import numpy as np
    exp = be.d.xpos[be.target]
    got = fc.scene["uuid-bicchiere_acqua"]
    assert abs(got["position_x"] - exp[0]) < 1e-6 and abs(got["position_y"] - exp[1]) < 1e-6
    assert fc.scene["uuid-flusso_acqua"]["position_x"] != -0.006            # il getto segue il bicchiere
    assert any("scena Cyberwave aggiornata" in l for l in logs)
    n = fc.n_updates
    live._sig = None
    live.step()                                                               # niente di nuovo: nessun update
    assert fc.n_updates == n


def test_scena_non_toccata_a_simulazione_accesa():
    fc, be, live, logs, cups = _setup([(5.5, 18.1), (16.1, 14.7), (15.1, 6.2)])
    be.cloud_on = True
    live.step()
    assert fc.n_updates == 0 and any("simulazione cloud accesa" in l for l in logs)


def test_bicchieri_vicini_come_sul_tavolo_vero():
    """27 dic: caffè (5.6,18.1) e vuoto (5.6,11.3) a 6.8 cm sul tavolo vero: la scena va aggiornata."""
    fc, be, live, logs, cups = _setup([(5.6, 18.1), (5.6, 11.3), (15.3, 6.2)])
    assert live.step()
    assert any("scena Cyberwave aggiornata" in l for l in logs), logs
    assert fc.scene["uuid-bicchiere_caffe"]["position_x"] != 0.072            # V11.9: caffè spostato dove lo vede la camera
