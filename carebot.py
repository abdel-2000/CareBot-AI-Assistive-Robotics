"""Costruisce il sistema CareBot: bus + agenti + backend."""
from __future__ import annotations

import json
import time
from pathlib import Path

from agents.conversation_agent import ConversationAgent
from agents.digital_twin_agent import DigitalTwinAgent
from agents.execution_agent import ExecutionAgent
from agents.human_tracking_agent import HumanTrackingAgent
from agents.motion_agent import MotionAgent
from agents.orchestrator_agent import OrchestratorAgent
from agents.perception_agent import PerceptionAgent
from backends.dry_run_backend import DryRunBackend
from protocols.bus import MessageBus
from protocols.messages import Message
from safety.safety_controller import SafetyController
from vision.scene_client import SceneClient

ROOT = Path(__file__).resolve().parent


# Solo per i test automatici delle versioni precedenti (V1-V5): permette di disattivare, NEI TEST,
# la conferma dell'utente (R9), così i vecchi test restano uguali. Il programma vero non lo usa mai.
CONFIG_OVERRIDES: dict = {}


def load_config(path: Path | None = None) -> dict:
    path = path or ROOT / "config" / "carebot_v10.json"
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    for section, values in CONFIG_OVERRIDES.items():
        cfg.setdefault(section, {}).update(values)
    import os
    if os.environ.get("CAREBOT_SCENE_XML"):            # scena MuJoCo diversa (es. prove senza mesh)
        cfg["motion"]["scene_xml"] = os.environ["CAREBOT_SCENE_XML"]
    return cfg


def make_backend(name: str, verbose: bool = False, cfg: dict | None = None, video: str = "",
                 viewer: bool = False, real_time: bool = False, driver=None):
    if name == "dry_run":
        from motion.water import GlassWater
        return DryRunBackend(verbose=verbose, water=GlassWater.from_config(cfg))
    if name == "mujoco":
        from backends.mujoco_backend import MuJoCoBackend
        c = cfg or load_config()
        b = c.get("backend_mujoco", {})
        return MuJoCoBackend(c["motion"]["scene_xml"], target_body=b.get("target_body", "bicchiere_acqua"),
                             video=video, viewer=viewer, real_time=real_time,
                             max_penetration_m=b.get("max_penetration_m", 0.002),
                             hold_tolerance_m=b.get("hold_tolerance_m", 0.04),
                             joint_tolerance_rad=b.get("joint_tolerance_rad", 0.15),
                             max_disturbance_m=b.get("max_disturbance_m", 0.01),
                             grasp_center=c["motion"].get("grasp_center_in_gripper_m"),
                             glass_height_m=c["robot"].get("drink", {}).get("glass_height_m", 0.09),
                             max_lip_compression_m=b.get("max_lip_compression_m", 0.008),
                             camera=b.get("camera", "vista_video"), verbose=verbose,
                             water_cfg=c["robot"].get("drink", {}).get("water", {}))
    if name in ("lerobot", "fake_robot"):
        return make_lerobot_backend(cfg or load_config(), fake=(name == "fake_robot"), verbose=verbose,
                                    move=bool((cfg or {}).get("_move_real_robot", name == "fake_robot")),
                                    driver=driver)
    raise ValueError(f"backend '{name}' non disponibile")


def make_lerobot_backend(c: dict, fake: bool = False, verbose: bool = False, move: bool = False, driver=None):
    """V10: SO-101 vero (LeRobot) o finto. Gemello MuJoCo per prevedere gli urti con i giunti MISURATI."""
    from backends.joint_map import JointMap
    from backends.lerobot_backend import LeRobotBackend
    from backends.so101_driver import FakeSO101, SO101Driver
    from motion.kinematics import HOME
    lr = c.get("lerobot", {})
    jm = JointMap(lr)
    if driver is None:
        warp = float(lr.get("fake_time_warp", 1.0)) if fake else 1.0
        driver = (FakeSO101(start=jm.to_robot(HOME + [1.0]), speed_deg_s=90.0 * warp,
                            max_relative_target_deg=lr.get("max_relative_target_deg", 5.0) * warp)
                  if fake else SO101Driver(lr.get("port", "/dev/ttyACM0"), lr.get("id", "carebot_so101"),
                                           lr.get("max_relative_target_deg", 5.0)))
    twin = make_backend("mujoco", False, c)                     # solo per prevedere: non muove niente
    return LeRobotBackend(driver, jm, twin=twin, move=move, fake=fake, rate_hz=lr.get("rate_hz", 30.0),
                          time_warp=float(lr.get("fake_time_warp", 1.0)) if fake else 1.0,
                          track_tol_rad=lr.get("track_tol_rad", 0.15), track_time_s=lr.get("track_time_s", 0.3),
                          settle_s=lr.get("settle_s", 1.5), joint_tol_rad=lr.get("joint_tol_rad", 0.10),
                          verbose=verbose)


def make_kinematics(cfg: dict):
    """IK del SO-101 (serve MuJoCo in carebot_venv). Limiti = quelli del Safety Controller."""
    from motion.kinematics import SO101Kinematics
    s = cfg.get("safety", {})
    return SO101Kinematics(cfg["motion"]["scene_xml"], s.get("joint_limits_rad"), s.get("joint_margin_rad", 0.05),
                           cfg["motion"].get("max_ik_error_m", 0.003),
                           grasp_center=cfg["motion"].get("grasp_center_in_gripper_m"))


def make_scene_client(cfg: dict, no_yolo: bool = False) -> SceneClient:
    p = cfg["perception"]
    save = str(ROOT / p["save_image"]) if p.get("save_image") else ""
    return SceneClient(p["python"], p["scene_dir"], p.get("camera", "cam_tavolo"), save,
                       p.get("timeout_s", 180), no_yolo=no_yolo, mujoco_gl=p.get("mujoco_gl", "egl"))


def build(config: dict | None = None, say=None, log: bool = True, verbose: bool = False,
          speaker=None, scene_client: SceneClient | None = None, mouth_listener=None,
          kinematics=None, backend=None) -> MessageBus:
    """scene_client=None -> posizioni simulate dal config (V1/V2); altrimenti scena MuJoCo + YOLOE (V3)."""
    cfg = config or load_config()
    log_path = ROOT / "logs" / f"carebot_{time.strftime('%Y%m%d_%H%M%S')}.jsonl" if log else None
    bus = MessageBus(log_path)
    kw = {"say": say} if say else {}
    safety_log = ROOT / "logs" / f"safety_{time.strftime('%Y%m%d_%H%M%S')}.jsonl" if log else None
    safety = SafetyController(cfg.get("safety"), log_path=safety_log)   # UNO solo, condiviso
    for agent in (
        OrchestratorAgent(safety=safety, **kw),
        ConversationAgent(speaker=speaker, **kw),
        PerceptionAgent(cfg["scene"], client=scene_client,
                        min_confidence=cfg.get("perception", {}).get("min_confidence", 0.25), **kw),
        HumanTrackingAgent(cfg["scene"], client=scene_client, mouth_listener=mouth_listener,
                           tracking_cfg=cfg.get("human_tracking"), **kw),
        MotionAgent(cfg["robot"], kinematics=kinematics, **kw),
        ExecutionAgent(backend or make_backend(cfg.get("backend", "dry_run"), verbose, cfg), safety=safety, **kw),
        DigitalTwinAgent(**kw),
    ):
        bus.register(agent)
    safety.tracking_probe = bus.agents["human_tracking"].tracking_status   # R7: tracking prima di ogni passo
    be = bus.agents["execution"].backend
    if getattr(be, "name", "") == "lerobot":                                # V10: robot vero o finto
        lr = cfg.get("lerobot", {})
        bus.agents["motion"].time_scale = float(lr.get("time_scale", 2.0))
        orch = bus.agents["orchestrator"]
        orch.stage = lr.get("stage", "senza_persona")
        orch.cycles_log = str(ROOT / lr.get("cycles_log", "logs/cicli_robot_vero.jsonl"))
    safety.mouth_probe = bus.agents["human_tracking"].mouth_status         # R13: bocca aperta prima del labbro
    return bus


def user_says(bus: MessageBus, text: str, lang: str | None = None) -> Message:
    """lang: lingua rilevata da Whisper (None = la indovina il Conversation Agent)."""
    return bus.send(Message("user", "orchestrator", "user_input", {"text": text, "lang": lang}))
