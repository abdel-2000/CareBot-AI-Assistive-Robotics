"""Test V8.1: acqua onesta. Si beve solo se l'acqua arriva davvero al bordo dal lato del labbro.

Esecuzione:  ~/carebot_venv/bin/python -m unittest tests.test_v81_acqua -v
"""
import copy
import math
import os
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from carebot import build, load_config, make_backend, make_kinematics, user_says  # noqa: E402
from motion.water import GlassWater  # noqa: E402
from agents.conversation_agent import final_text  # noqa: E402

try:
    import mujoco  # noqa: F401
    import scipy  # noqa: F401
    HAVE_MJ = True
    MJ_OK = mujoco.__version__.startswith("3.17")
except ImportError:
    HAVE_MJ = MJ_OK = False
SCENE = os.path.expanduser(os.environ.get("CAREBOT_SCENE_XML", load_config()["motion"]["scene_xml"]))
READY = HAVE_MJ and os.path.exists(SCENE)


def cfg(fill=None, confirm=False):
    c = copy.deepcopy(load_config())
    c["motion"]["scene_xml"] = SCENE
    c["safety"]["require_confirmation"] = confirm
    if fill is not None:
        c["robot"]["drink"]["water"]["fill_level_m"] = fill
    return c


class WaterModel(unittest.TestCase):
    def test_half_glass_never_reaches_lip(self):
        w = GlassWater(fill_level_m=0.0592)           # livello della scena so101_bere_v7
        self.assertEqual(w.drink(25), 0.0)
        self.assertEqual(w.drink(32), 0.0)
        self.assertGreater(w.min_tilt_deg(), 40.0)     # servirebbero > 40 gradi: oltre R12 e il polso

    def test_full_glass_two_real_sips(self):
        w = GlassWater(fill_level_m=0.080)
        a, b = w.drink(25, 1), w.drink(32, 2)
        self.assertGreater(a, 3.0)
        self.assertGreater(b, a)
        s = w.summary()
        self.assertEqual(s["sips_reached_lip"], 2)
        self.assertAlmostEqual(s["ml"], a + b, delta=0.2)

    def test_volume_is_consistent(self):
        w = GlassWater(fill_level_m=0.080)
        start = w.level
        got = w.drink(32)
        self.assertAlmostEqual(got, (start - w.level) * math.pi * w.R ** 2 * 1e6, places=3)

    def test_after_sip_surface_is_at_rim_or_sip_limit(self):
        w = GlassWater(fill_level_m=0.085, max_sip_ml=1000)
        w.drink(30)
        self.assertAlmostEqual(w.lip_side_height(30), w.rim, places=6)   # esce solo l'acqua sopra il bordo
        w = GlassWater(fill_level_m=0.085, max_sip_ml=5)
        self.assertAlmostEqual(w.drink(30), 5.0, places=3)

    def test_surface_never_uncovers_bottom_in_this_version(self):
        for fill in (0.0592, 0.07, 0.08, 0.088):
            w = GlassWater(fill_level_m=fill)
            for t in (15, 25, 32, 40):
                self.assertGreater(w.level - w.R * math.tan(math.radians(t)), w.bottom, (fill, t))


class PerTask(unittest.TestCase):
    def test_v91_second_drink_counted_from_zero(self):
        w = GlassWater(fill_level_m=0.080)
        w.drink(25, 1), w.drink(32, 2)
        w.new_task()
        w.drink(25, 1), w.drink(32, 2)
        s = w.summary()
        self.assertEqual((s["sips_done"], s["sips_reached_lip"], s["ml"]), (2, 0, 0.0))   # troppo vuoto ormai
        self.assertEqual(s["level_start_mm"], s["level_end_mm"])


class HonestText(unittest.TestCase):
    def test_texts(self):
        self.assertTrue(final_text({"status": "done", "sips": 2, "sips_tried": 2}, "it").startswith("Hai bevuto 2"))
        t = final_text({"status": "done", "sips": 0, "sips_tried": 2}, "it")
        self.assertIn("non è arrivata", t)
        self.assertNotIn("bevuto", t)
        for lang in ("en", "fr", "ar"):
            self.assertNotEqual(final_text({"status": "done", "sips": 0, "sips_tried": 2}, lang),
                                final_text({"status": "done", "sips": 2, "sips_tried": 2}, lang))


@unittest.skipUnless(READY, "MuJoCo/scipy o scena mancanti")
class DryRunWater(unittest.TestCase):
    def run_fill(self, fill):
        c = cfg(fill)
        spoken = []
        bus = build(c, log=False, say=lambda w, t: spoken.append(t), kinematics=make_kinematics(c),
                    backend=make_backend("dry_run", False, c))
        return user_says(bus, "voglio bere", "it").payload, spoken

    def test_full(self):
        r, spoken = self.run_fill(0.080)
        self.assertEqual((r["sips"], r["sips_tried"]), (2, 2))
        self.assertGreater(r["ml"], 10)
        self.assertTrue(spoken[-1].startswith("Hai bevuto 2 sorsi"))

    def test_half_glass_is_said_honestly(self):
        r, spoken = self.run_fill(0.0592)
        self.assertEqual((r["sips"], r["sips_tried"], r["ml"]), (0, 2, 0.0))
        self.assertIn("non è arrivata", spoken[-1])


@unittest.skipUnless(READY, "MuJoCo/scipy o scena mancanti")
@unittest.skipUnless(MJ_OK, "fisica testata solo con MuJoCo 3.17.0 (requirements.txt)")
class MuJoCoWater(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        c = cfg(0.080)
        cls.be = make_backend("mujoco", False, c)
        cls.first = cls.be.water.level
        bus = build(c, log=False, say=lambda *a: None, kinematics=make_kinematics(c), backend=cls.be)
        cls.r = user_says(bus, "voglio bere", "it").payload

    def test_drank_with_measured_tilt(self):
        self.assertEqual(self.r["sips"], 2)
        s = self.be.drink_summary()["sips"]
        self.assertAlmostEqual(s[0]["tilt_deg"], 25, delta=2)
        self.assertAlmostEqual(s[1]["tilt_deg"], 32, delta=2)
        self.assertLess(self.be.water.level, self.first)

    def test_old_rigid_water_hidden_scene_file_untouched(self):
        b = self.be
        rigid = [g for g in range(b.m.ngeom) if b.m.geom_bodyid[g] == b.target and b.m.geom_contype[g] == 0
                 and b.m.geom_type[g] == b.mj.mjtGeom.mjGEOM_CYLINDER]
        self.assertTrue(rigid)
        self.assertTrue(all(b.m.geom_rgba[g][3] == 0 for g in rigid))
        self.assertNotIn("cb_acqua", Path(SCENE).read_text())

    def test_discs_horizontal_inside_glass_below_surface(self):
        b = self.be
        q = b.d.qpos.copy()
        # bicchiere inclinato di 30 gradi a mano (solo per il disegno): i dischi restano orizzontali
        adr = b.m.jnt_qposadr[b.m.body_jntadr[b.target]]
        t = math.radians(30)
        b.d.qpos[adr + 3:adr + 7] = [math.cos(t / 2), math.sin(t / 2), 0, 0]
        b.mj.mj_kinematics(b.m, b.d)
        b._update_water()
        c = b.d.xpos[b.target]
        a = b.d.xmat[b.target].reshape(3, 3)[:, 2]
        z_surf = c[2] + a[2] * b.water.level
        for mid, g in zip(b.water_mocap, b.water_geoms):
            self.assertTrue(np.allclose(b.d.mocap_quat[mid], [1, 0, 0, 0]))
            top = b.d.mocap_pos[mid][2] + b.m.geom_size[g][1]
            self.assertLessEqual(top, z_surf + 1e-6)
            self.assertLessEqual(b.m.geom_size[g][0], b.water.R + 1e-9)
            # V8.2: tutto il bordo del disco è dentro il vetro (raggio <= R, fra fondo e bordo)
            r = b.m.geom_size[g][0]
            if r <= 0:
                continue
            u = np.array([a[0], a[1], 0.0]); u /= np.linalg.norm(u)
            vv = np.cross(a, u); vv /= np.linalg.norm(vv)
            for t in np.linspace(0, 2 * np.pi, 36):
                q2 = b.d.mocap_pos[mid] + r * (np.cos(t) * u + np.sin(t) * vv) - c
                ax = q2 @ a
                self.assertLessEqual(np.linalg.norm(q2 - ax * a), b.water.R + 1e-6)
                self.assertGreaterEqual(ax, b.water.bottom - 1e-6)
                self.assertLessEqual(ax, b.water.rim + 1e-6)

    def test_v82_bottom_corner_is_filled(self):
        """Inclinato di 30 gradi: il disco più basso deve stare vicino all'angolo basso, non sull'asse."""
        b = self.be
        q = b.d.qpos.copy()
        adr = b.m.jnt_qposadr[b.m.body_jntadr[b.target]]
        t = math.radians(30)
        b.d.qpos[adr + 3:adr + 7] = [math.cos(t / 2), math.sin(t / 2), 0, 0]
        b.mj.mj_kinematics(b.m, b.d)
        b._update_water()
        a = b.d.xmat[b.target].reshape(3, 3)[:, 2]
        c = b.d.xpos[b.target]
        zz = np.array([0.0, 0.0, 1.0])
        down = -(zz - a[2] * a) / np.linalg.norm(zz - a[2] * a)   # nel piano del fondo, verso il basso
        low = c + a * b.water.bottom + b.water.R * down           # angolo più basso dentro il bicchiere
        low_disc = min(b.water_mocap, key=lambda m: b.d.mocap_pos[m][2])
        self.assertLess(np.linalg.norm(b.d.mocap_pos[low_disc] - low), 0.012)
        sizes = [b.m.geom_size[g][0] for g in b.water_geoms]
        self.assertGreater(np.mean(sizes), 0.6 * b.water.R)    # pieno: dischi grandi, non solo un cono sottile
        b.d.qpos[:] = q
        b.mj.mj_kinematics(b.m, b.d)
        b.d.qpos[:] = q
        b.mj.mj_kinematics(b.m, b.d)


if __name__ == "__main__":
    unittest.main()
