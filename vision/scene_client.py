"""Client della scena (V3): lancia il perception worker nel suo ambiente Python
e restituisce il risultato. Un solo lancio per compito (cache per task_id),
così Perception e Human Tracking usano la STESSA foto.

Nella V5 questo diventerà un server MCP ("tool" di percezione).
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

WORKER = Path(__file__).resolve().parent / "perception_worker.py"


class SceneClient:
    def __init__(self, python: str, scene_dir: str, camera: str = "cam_tavolo",
                 save_image: str = "", timeout_s: float = 180, no_yolo: bool = False, runner=None,
                 mujoco_gl: str = "egl"):
        self.python = os.path.expanduser(python)
        self.scene_dir = scene_dir
        self.camera = camera
        self.save_image = save_image
        self.timeout_s = timeout_s
        self.no_yolo = no_yolo
        self.mujoco_gl = mujoco_gl   # "egl": senza, MuJoCo + PyTorch vanno in crash (segfault) su questo PC
        self._runner = runner or self._run_subprocess   # i test passano un runner finto
        self._cache: dict[str, dict] = {}

    def command(self) -> list[str]:
        cmd = [self.python, str(WORKER), "--scene-dir", self.scene_dir, "--camera", self.camera]
        if self.save_image:
            cmd += ["--save", self.save_image]
        if self.no_yolo:
            cmd.append("--no-yolo")
        return cmd

    def _run_subprocess(self, cmd: list[str]) -> str:
        if not os.path.exists(cmd[0]):
            raise RuntimeError(f"Python della percezione non trovato: {cmd[0]}")
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout_s,
                           env=self.environment())
        if p.returncode != 0 and "CAREBOT_JSON:" not in p.stdout:
            if p.returncode < 0 or p.returncode == 139:
                raise RuntimeError(f"perception worker in crash (codice {p.returncode}, segfault): "
                                   f"controlla MUJOCO_GL (ora '{self.mujoco_gl}')")
            tail = (p.stderr or p.stdout).strip().splitlines()[-3:]
            raise RuntimeError(f"perception worker fallito (codice {p.returncode}): " + " | ".join(tail))
        return p.stdout

    def environment(self) -> dict:
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)   # niente pacchetti ROS 2 nell'ambiente della percezione
        if self.mujoco_gl and not env.get("MUJOCO_GL"):
            env["MUJOCO_GL"] = self.mujoco_gl
        return env

    def snapshot(self, task_id: str) -> dict:
        if task_id in self._cache:
            return self._cache[task_id]
        out = self._runner(self.command())
        lines = [l for l in out.splitlines() if l.startswith("CAREBOT_JSON:")]
        if not lines:
            raise RuntimeError("perception worker: nessun risultato JSON")
        data = json.loads(lines[-1][len("CAREBOT_JSON:"):])
        if not data.get("ok"):
            raise RuntimeError(data.get("error", "perception worker: errore"))
        self._cache = {task_id: data}   # tiene solo l'ultimo compito
        return data
