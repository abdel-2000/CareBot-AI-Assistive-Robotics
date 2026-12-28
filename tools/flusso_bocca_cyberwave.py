"""V11.11 — FLUSSO D'ACQUA bordo -> bocca nel cloud: SOLO GRAFICA (non è una simulazione dei fluidi).

Un velo d'acqua azzurro, sottile (1.5 mm), largo 16 mm e lungo 16 mm, che parte dal bordo del bicchiere sopra il
labbro inferiore ed entra nell'apertura della bocca (profilo del viso del cloud, 28 dic). Un solo giunto prismatico "flusso_bocca_x": 0 = visibile sul labbro,
-0.06 = nascosto 6 cm dentro la testa. Nessuna collisione: non tocca né il bicchiere né il viso, non spinge niente.
CareBot V11.11 lo accende durante l'attesa del sorso e lo spegne quando il bicchiere si raddrizza o allo STOP.

    ~/cwml_venv/bin/python tools/flusso_bocca_cyberwave.py crea        # GRATIS: scrive l'URDF (+zip) in ~/BACKUP_CYBERWAVE/flusso_bocca
    ~/cwml_venv/bin/python tools/flusso_bocca_cyberwave.py controlla   # GRATIS, sola lettura: c'è il twin? ha il motore? dov'è?
    ~/cwml_venv/bin/python tools/flusso_bocca_cyberwave.py motore [--applica]    # aggiunge il motore al twin (backup)
    ~/cwml_venv/bin/python tools/flusso_bocca_cyberwave.py posiziona   # GRATIS, PROVA: dice dove lo metterebbe
    ~/cwml_venv/bin/python tools/flusso_bocca_cyberwave.py posiziona --applica   # sposta il twin sul labbro (backup prima)

Il caricamento dell'asset (URDF) nel cloud si fa dal sito, come per la bottiglia aperta del 7 dic; poi il twin
"flusso_bocca" va messo nell'ambiente "SO-101 Bere (Copy)" con base fissa. Il motore si aggiunge allo schema del
twin (/actuators): 'controlla' dice se c'è già.
"""
from __future__ import annotations

import inspect
import json
import os
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = Path.home() / "BACKUP_CYBERWAVE" / "flusso_bocca"
NOME = "flusso_bocca"
GIUNTO = "flusso_bocca_x"

URDF = """<?xml version="1.0"?>
<!-- CareBot V11.11: flusso d'acqua bordo->bocca, SOLO GRAFICA (nessuna collisione, non è una simulazione dei fluidi).
     Origine = punta del labbro inferiore. La persona guarda verso -x (verso il robot): +x = dentro la bocca. -->
<robot name="flusso_bocca">
  <material name="acqua"><color rgba="0.55 0.78 1.0 0.75"/></material>
  <link name="base_flusso">
    <inertial><origin xyz="0 0 0"/><mass value="0.01"/><inertia ixx="1e-6" iyy="1e-6" izz="1e-6" ixy="0" ixz="0" iyz="0"/></inertial>
  </link>
  <link name="velo">
    <inertial><origin xyz="0.005 0 -0.002"/><mass value="0.005"/><inertia ixx="1e-7" iyy="1e-7" izz="1e-7" ixy="0" ixz="0" iyz="0"/></inertial>
    <!-- V11.11.1 (profilo del viso del cloud): dal bordo del bicchiere, sopra il labbro inferiore (z 1.018), DENTRO
         l'apertura della bocca (z 1.020-1.026, profonda fino a x 0.55): velo quasi orizzontale, leggermente in salita -->
    <visual>
      <origin xyz="0.007 0 0.0025" rpy="0 -0.15 0"/>
      <geometry><box size="0.016 0.016 0.0015"/></geometry>
      <material name="acqua"/>
    </visual>
    <!-- filo sottile sul bordo del bicchiere: si vede anche di lato -->
    <visual>
      <origin xyz="-0.001 0 0.0008" rpy="1.5708 0 0"/>
      <geometry><cylinder radius="0.0012" length="0.014"/></geometry>
      <material name="acqua"/>
    </visual>
  </link>
  <joint name="flusso_bocca_x" type="prismatic">
    <parent link="base_flusso"/>
    <child link="velo"/>
    <origin xyz="0 0 0" rpy="0 0 0"/>
    <axis xyz="-1 0 0"/>
    <limit lower="-0.06" upper="0.0" effort="5" velocity="1"/>
    <dynamics damping="0.5"/>
  </joint>
</robot>
"""

MOTORE = {"name": GIUNTO, "joint": GIUNTO, "type": "position", "kp": 50.0, "kd": 2.0, "force_range": [-5.0, 5.0],
          "control_range": [-0.06, 0.0]}           # stessa forma dei motori della persona (schema del 28 dic)


def _cw():
    os.environ["CYBERWAVE_API_KEY"] = Path("~/.config/cyberwave/api_key").expanduser().read_text().strip()
    from cyberwave import Cyberwave
    return Cyberwave()


def _env_twins(cw):
    try:
        cfg = json.loads((ROOT / "config" / "carebot_v10.json").read_text())
    except Exception:
        cfg = {}
    name = os.environ.get("CAREBOT_CW_ENV") or cfg.get("cyberwave", {}).get("ambiente", "SO-101 Bere (Copy)")
    envs = {e.name: e for e in cw.environments.list()}
    if name not in envs:
        raise SystemExit(f'ambiente "{name}" non trovato')
    env = envs[name]
    return name, {t.name: t for t in cw.twins.list() if str(t.environment_uuid) == str(env.uuid)}, cfg


def crea() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    f = OUT / "flusso_bocca.urdf"
    f.write_text(URDF)
    z = OUT / "flusso_bocca_urdf.zip"
    with zipfile.ZipFile(z, "w") as zz:
        zz.write(f, "flusso_bocca.urdf")
    (OUT / "motore_flusso_bocca.json").write_text(json.dumps(MOTORE, indent=1))
    print(f"scritti: {f}\n         {z}\n         {OUT / 'motore_flusso_bocca.json'} (il motore da mettere in /actuators)")
    try:
        import mujoco
        m = mujoco.MjModel.from_xml_string(URDF.replace('<?xml version="1.0"?>', ""))
        print(f"controllo con MuJoCo: {m.nbody - 1} corpi, {m.njnt} giunto, {m.ngeom} geometrie, "
              f"collisioni attive: {int(sum(1 for g in range(m.ngeom) if m.geom_contype[g] or m.geom_conaffinity[g]))} "
              "(le visual dell'URDF in MuJoCo diventano geom: nel cloud vanno con collisione DISATTIVATA)")
    except Exception as e:
        print(f"(controllo MuJoCo saltato: {type(e).__name__}: {e})")
    return 0


def controlla() -> int:
    cw = _cw()
    name, T, _ = _env_twins(cw)
    t = T.get(NOME)
    if t is None:
        print(f'nel "{name}" il twin "{NOME}" NON c\'è: CareBot va lo stesso, senza flusso grafico')
        return 1
    r = cw.twins.get_raw(str(t.uuid)).to_dict()
    us = r.get("universal_schema") or {}
    att = [a.get("joint") for a in (us.get("actuators") or [])]
    giunti = [j.get("name") for j in (us.get("joints") or []) if isinstance(j, dict)]
    pos = [r.get(f"position_{a}") for a in "xyz"]
    print(f'twin "{NOME}": posizione {pos}, giunti {giunti}, motori {att}')
    print("OK: CareBot lo userà" if GIUNTO in att else f"manca il motore {GIUNTO} in /actuators (vedi motore_flusso_bocca.json)")
    return 0 if GIUNTO in att else 1


def motore(applica: bool) -> int:
    """aggiunge il motore flusso_bocca_x allo schema del TWIN (/actuators), come per la persona. Backup prima."""
    cw = _cw()
    name, T, _ = _env_twins(cw)
    t = T.get(NOME)
    if t is None:
        print(f'il twin "{NOME}" non c\'è ancora in "{name}"')
        return 1
    r = cw.twins.get_raw(str(t.uuid)).to_dict()
    us = r.get("universal_schema") or {}
    att = list(us.get("actuators") or [])
    giunti = [j.get("name") for j in (us.get("joints") or []) if isinstance(j, dict)]
    print(f"giunti del twin {giunti}, motori {[a.get('joint') for a in att]}")
    print(f"cw.twins.patch_universal_schema{inspect.signature(cw.twins.patch_universal_schema)}")
    if GIUNTO not in giunti:
        print(f"!! il twin non ha il giunto {GIUNTO}: l'asset caricato non è flusso_bocca.urdf")
        return 1
    if any(a.get("joint") == GIUNTO for a in att):
        print("il motore c'è già: niente da fare")
        return 0
    nuovi = att + [MOTORE]
    if not applica:
        print(f"PROVA: metterei /actuators = {nuovi}. Per farlo: motore --applica")
        return 0
    b = Path.home() / "BACKUP_CYBERWAVE" / f"flusso_bocca_schema_prima_{time.strftime('%Y%m%d_%H%M%S')}.json"
    b.write_text(json.dumps(us, indent=1, default=str))
    cw.twins.patch_universal_schema(str(t.uuid), path="/actuators", value=nuovi, op="add")   # JSON Patch "add" crea o sostituisce
    r = cw.twins.get_raw(str(t.uuid)).to_dict()
    att = [a.get("joint") for a in ((r.get("universal_schema") or {}).get("actuators") or [])]
    print(f"fatto (backup {b}): motori {att}")
    return 0 if GIUNTO in att else 1


def posiziona(applica: bool) -> int:
    from backends.cyberwave_backend import labbro_cloud
    cw = _cw()
    name, T, cfg = _env_twins(cw)
    lip, fonte = labbro_cloud(cfg.get("cyberwave", {}))
    t = T.get(NOME)
    if t is None:
        print(f'il twin "{NOME}" non c\'è ancora in "{name}". Labbro del cloud: {lip} ({fonte})')
        return 1
    r = cw.twins.get_raw(str(t.uuid)).to_dict()
    prima = {k: r.get(k) for k in ("position_x", "position_y", "position_z", "rotation_w", "rotation_x", "rotation_y",
                                   "rotation_z")}
    print(f"ora: {prima}\nandrebbe sul labbro del cloud: {lip} ({fonte}), rotazione 1,0,0,0")
    if not applica:
        print("PROVA: niente modificato. Per farlo: --applica")
        return 0
    b = Path.home() / "BACKUP_CYBERWAVE" / f"flusso_bocca_prima_{time.strftime('%Y%m%d_%H%M%S')}.json"
    b.parent.mkdir(exist_ok=True)
    b.write_text(json.dumps(prima, indent=1, default=str))
    cw.twins.update(str(t.uuid), position_x=lip[0], position_y=lip[1], position_z=lip[2],
                    rotation_w=1.0, rotation_x=0.0, rotation_y=0.0, rotation_z=0.0)
    r = cw.twins.get_raw(str(t.uuid)).to_dict()
    print(f"fatto (backup {b}): {[r.get(f'position_{a}') for a in 'xyz']}")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "crea":
        sys.exit(crea())
    if cmd == "controlla":
        sys.exit(controlla())
    if cmd == "motore":
        sys.exit(motore("--applica" in sys.argv))
    if cmd == "posiziona":
        sys.exit(posiziona("--applica" in sys.argv))
    print(__doc__)
    sys.exit(2)
