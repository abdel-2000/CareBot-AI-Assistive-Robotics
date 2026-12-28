"""V11.5: collegamento Cyberwave con un cloud FINTO (gratis): limiti del cloud, guardiano della coda, prova di risposta."""
import os
import sys
import time

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
from prova_cloud_finto import FakeCloud, _Schema  # noqa: E402
from backends.cyberwave_link import CloudLink, CodaCloud  # noqa: E402

HOME6 = [1.0, -1.6, 1.5, 1.0, 0.0, 1.0]


def _link(**kw):
    kw.setdefault("objects", lambda: {"bicchiere_acqua": ([0.0, -0.24, 0.72], [1.0, 0.0, 0.0, 0.0])})
    fc = FakeCloud(HOME6, **kw)
    L = CloudLink(fc, _Schema, home6=HOME6, coda_s=1.5, attesa_max_s=4.0, log=lambda *a: None)
    return fc, L


def test_controllo_gratis_non_accende_niente():
    fc, L = _link()
    assert L.GJ == FakeCloud.GJ and L.home_error_rad() < 1e-9
    assert L.sim is None and fc.alive is False and fc.n_actions == 0


def test_posa_fuori_dai_limiti_del_cloud_non_viene_mandata():
    fc, L = _link()
    q = np.array(HOME6)
    q[2] = np.radians(95)                            # gomito: limite del cloud 90 gradi
    with pytest.raises(RuntimeError, match="fuori dai limiti"):
        L.manda(q, 500, "prova")
    assert fc.n_actions == 0


def test_cloud_in_coda_stop():
    fc, L = _link(latency=30.0)
    L.avvia(60)
    q = np.array(HOME6)
    q[0] += 0.3
    L.manda(q, 300, "muovi")
    t0 = time.time()
    with pytest.raises(CodaCloud):
        while time.time() - t0 < 10:
            L.controlla_coda("muovi")
            time.sleep(0.1)
    L.ferma()
    assert fc.alive is False


def test_cloud_veloce_arriva():
    fc, L = _link(latency=0.1)
    L.avvia(60)
    q = np.array(HOME6)
    q[0] += 0.3
    L.manda(q, 300, "muovi")
    assert L.aspetta_arrivo(q, "muovi", timeout=5, tol=0.02) < 5
    L.ferma()


def test_cloud_in_ritardo_si_aspetta_e_si_arriva():
    """28 dic: il cloud esegue i comandi con 1-4,4 s di ritardo, poi va verso il comando giusto: non è una coda."""
    fc, L = _link(latency=3.0)                    # ritardo > coda_s (1,5 s) ma < attesa_max_s (4 s)
    L.avvia(60)
    time.sleep(3.5)                               # il comando "HOME (sveglia)" arriva
    q = np.array(HOME6)
    q[0] += 0.3
    L.manda(q, 300, "muovi")
    assert L.aspetta_arrivo(q, "muovi", timeout=10, tol=0.02) < 10
    assert L.RITARDI and L.RITARDI[0][0] == "muovi"
    L.ferma()
