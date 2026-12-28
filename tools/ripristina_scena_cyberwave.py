"""V11.7: rimette le posizioni dei twin della scena "SO-101 Bere" come nel BACKUP (~/BACKUP_CYBERWAVE/scena_*.json).

    ~/cwml_venv/bin/python tools/ripristina_scena_cyberwave.py            # mostra le differenze (non cambia niente)
    ~/cwml_venv/bin/python tools/ripristina_scena_cyberwave.py --applica  # rimette le posizioni del backup più vecchio
    ~/cwml_venv/bin/python tools/ripristina_scena_cyberwave.py --applica --file ~/BACKUP_CYBERWAVE/scena_....json
Nessuna simulazione viene accesa.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analisi_cyberwave import OUT, _cw, _env_twins  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--applica", action="store_true")
ap.add_argument("--file", default=None)
a = ap.parse_args()
files = sorted(OUT.glob("scena_*.json"))
if not files and not a.file:
    raise SystemExit("nessun backup in ~/BACKUP_CYBERWAVE")
f = os.path.expanduser(a.file) if a.file else str(files[0])          # il PRIMO backup = scena originale
bk = json.load(open(f))
print(f"backup: {f} ({bk.get('salvato')})")
cw = _cw()
env, twins = _env_twins(cw)
T = {str(t.uuid): t for t in twins}
diff = 0
for t in bk["twins"]:
    r0 = t["raw"]
    if t["uuid"] not in T or r0.get("position_x") is None:
        continue
    r = cw.twins.get_raw(t["uuid"]).to_dict()
    p0 = [r0.get(k) for k in ("position_x", "position_y", "position_z")]
    p = [r.get(k) for k in ("position_x", "position_y", "position_z")]
    if all(abs(float(x) - float(y)) < 1e-5 for x, y in zip(p, p0)):
        continue
    diff += 1
    print(f"   {t['name']:<20} ora {p}  backup {p0}")
    if a.applica:
        cw.twins.update(t["uuid"], position_x=p0[0], position_y=p0[1], position_z=p0[2])
        print(f"      -> rimesso {[cw.twins.get_raw(t['uuid']).to_dict().get(k) for k in ('position_x', 'position_y', 'position_z')]}")
print(f"{diff} twin diversi dal backup" + ("" if a.applica or not diff else "  (per rimetterli: --applica)"))
