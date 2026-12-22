"""V10: legge il SO-101 SENZA muoverlo (primo giorno con il robot).

    ~/lerobot_venv/bin/python -m backends.leggi_so101 --port /dev/ttyACM0
    ~/carebot_venv/bin/python -m backends.leggi_so101 --fake          (prova senza hardware)

Stampa i giunti in gradi (LeRobot) e in radianti del modello (con la mappa del config), e la
differenza con la posa HOME del modello. Serve a misurare segni e offset della mappa:
metti il braccio a mano nella posa HOME del modello e leggi gli offset proposti.
"""
from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backends.joint_map import JOINTS5, JointMap  # noqa: E402
from backends.so101_driver import FakeSO101, SO101Driver  # noqa: E402
from carebot import load_config  # noqa: E402
from motion.kinematics import HOME  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None)
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--volte", type=int, default=10)
    a = ap.parse_args()
    cfg = load_config().get("lerobot", {})
    jm = JointMap(cfg)
    drv = FakeSO101(start=jm.to_robot(HOME + [1.0])) if a.fake else \
        SO101Driver(a.port or cfg.get("port", "/dev/ttyACM0"), cfg.get("id", "carebot_so101"))
    drv.connect()
    print("SOLA LETTURA: nessun comando ai motori.\n")
    try:
        for _ in range(a.volte):
            pos = drv.read()
            q = jm.to_model(pos)
            print("  ".join(f"{m[:8]:>8} {pos[m]:7.1f}" for m in pos))
            time.sleep(0.2)
        print("\nmodello (rad):  " + "  ".join(f"{j[:8]} {v:+.3f}" for j, v in zip(JOINTS5, q)))
        print("HOME (rad):     " + "  ".join(f"{j[:8]} {v:+.3f}" for j, v in zip(JOINTS5, HOME)))
        print("\nSe il braccio è a mano nella posa HOME del modello, gli offset da mettere nel config sono:")
        for j, h in zip(JOINTS5, HOME):
            print(f'  "{j}": {{"sign": 1, "offset_deg": {pos[j] - math.degrees(h):.1f}}}')
        print("(il segno va controllato muovendo un giunto a mano: se il numero va al contrario del modello, sign = -1)")
    finally:
        drv.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
