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
    if name in ("mujoco", "cyberwave"):
        from backends.mujoco_backend import MuJoCoBackend
        c = cfg or load_config()
        b = c.get("backend_mujoco", {})
        cls, extra = MuJoCoBackend, {}
        if name == "cyberwave":                                        # V11.5: cloud Cyberwave + gemello locale
            from backends.cyberwave_backend import CyberwaveBackend
            cls, extra = CyberwaveBackend, make_cloud_link(c, pay=bool(c.get("_cloud_pay")), link=c.get("_cloud_link"))
        be = cls(c["motion"]["scene_xml"], target_body=b.get("target_body", "bicchiere_acqua"),
                             video=video, viewer=viewer, real_time=real_time,
                             max_penetration_m=b.get("max_penetration_m", 0.002),
                             hold_tolerance_m=b.get("hold_tolerance_m", 0.04),
                             joint_tolerance_rad=b.get("joint_tolerance_rad", 0.15),
                             max_disturbance_m=b.get("max_disturbance_m", 0.01),
                             grasp_center=c["motion"].get("grasp_center_in_gripper_m"),
                             glass_height_m=c["robot"].get("drink", {}).get("glass_height_m", 0.09),
                             max_lip_compression_m=b.get("max_lip_compression_m", 0.008),
                             camera=b.get("camera", "vista_video"), verbose=verbose,
                             water_cfg=c["robot"].get("drink", {}).get("water", {}), **extra)
        be.max_grasp_block = b.get("max_grasp_block_rad", 0.08)          # V11.2
        if name == "cyberwave" and c.get("cyberwave", {}).get("allinea_labbro", True):
            # V11.11: la persona del gemello sul labbro inferiore VERO del cloud; il piano mira lì (anche nel controllo gratis)
            from backends.cyberwave_backend import labbro_cloud
            lip, fonte = labbro_cloud(c.get("cyberwave", {}))
            mb = be.align_person(lip, fonte)
            person = c.get("scene", {}).get("person")
            if mb and person is not None:
                person["mouth_position_m"] = mb
                # bordo del bicchiere VERO del cloud (50 mm nella v18) sul labbro: raggio e distanza della v18.
                # Sono obiettivi del piano, NON regole: Safety Controller, labbro morbido (max 8 mm) e urti del
                # gemello restano uguali, e a 8 cm dalla bocca il cloud viene ricontrollato (max 3 mm dentro il labbro).
                cc = c.get("cyberwave", {})
                be.R_cloud = cc.get("raggio_bicchiere_cloud_m") or be._r_cloud()
                dr = c["robot"].setdefault("drink", {})
                dr["glass_radius_m"] = be.R_cloud
                dr["gap_m"] = cc.get("distanza_labbro_m", 0.002)
                be.cloud_report["bevuta_cloud"] = {"raggio_bicchiere_m": be.R_cloud, "distanza_dal_labbro_m": dr["gap_m"]}
                if cc.get("gemello_bicchiere_come_cloud", True):        # V12.2
                    be.match_cloud_glass(be.R_cloud)
                print(f"[cloud] bordo sul labbro del cloud: bicchiere r {be.R_cloud * 1000:.0f} mm, "
                      f"{dr['gap_m'] * 1000:.0f} mm prima della punta del labbro (come la v18)")
        return be
    if name in ("lerobot", "fake_robot"):
        return make_lerobot_backend(cfg or load_config(), fake=(name == "fake_robot"), verbose=verbose,
                                    move=bool((cfg or {}).get("_move_real_robot", name == "fake_robot")),
                                    driver=driver)
    raise ValueError(f"backend '{name}' non disponibile")


def make_cloud_link(c: dict, pay: bool = False, link=None) -> dict:
    """V11.5: collegamento a Cyberwave. Senza --accetto-costo fa solo il CONTROLLO GRATIS (nessuna simulazione).
    La chiave resta in ~/.config/cyberwave/api_key (mai nel codice). 'link' = cloud finto per le prove gratis."""
    from motion.kinematics import HOME
    cc = c.get("cyberwave", {})
    out = {"pay": pay, "glass_tol_m": cc.get("tolleranza_bicchiere_m", 0.020),
           "mouth_tol_m": cc.get("tolleranza_bocca_m", 0.012), "grasp_tol_m": cc.get("tolleranza_presa_m", 0.008),
           "max_cloud_s": cc.get("max_simulazione_s", 900)}
    if link is not None:
        out["link"] = link
        return out
    try:
        import os
        import sys as _s
        from pathlib import Path as _P
        libs = os.path.expanduser("~/cyberwave_libs")
        if os.path.isdir(libs) and libs not in _s.path:
            _s.path.append(libs)                     # IN FONDO: le librerie di carebot_venv hanno la precedenza
        os.environ["CYBERWAVE_API_KEY"] = _P("~/.config/cyberwave/api_key").expanduser().read_text().strip()
        from cyberwave import Cyberwave
        from cyberwave.rest.models.twin_action_request_schema import TwinActionRequestSchema
        from backends.cyberwave_link import CloudLink
        out["link"] = CloudLink(Cyberwave(), TwinActionRequestSchema, env_name=cc.get("ambiente", "SO-101 Bere"),
                                robot_twin=cc.get("twin_robot", "so101"), home6=list(HOME) + [1.0],
                                coda_s=cc.get("coda_s", 4.0), attesa_max_s=cc.get("attesa_max_s", 12.0))
    except Exception as exc:
        print(f"[cyberwave] NON collegato: {type(exc).__name__}: {exc}")
        out["link"] = None
    return out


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


def _zone_path(cfg: dict) -> str:
    """V11.4: la mappa della zona (la stessa che si copia nella camera posizione_bicchiere_v3_4)."""
    p = Path(cfg.get("ugreen", {}).get("zona_file", "zona_raggiungibile.json")).expanduser()
    return str(p if p.is_absolute() else ROOT / p)


def _table_to_base(cfg: dict):
    """V11.1: trasformazione tavolo (ArUco) -> base del robot. Per ora SIMULATA (vedi config ugreen)."""
    t = cfg.get("ugreen", {}).get("tavolo_to_base")
    if not t:
        return None
    from vision.table_to_base import TableToBase
    return TableToBase(t)


def build(config: dict | None = None, say=None, log: bool = True, verbose: bool = False,
          speaker=None, scene_client: SceneClient | None = None, mouth_listener=None,
          kinematics=None, backend=None, cups_listener=None) -> MessageBus:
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
                        min_confidence=cfg.get("perception", {}).get("min_confidence", 0.25),
                        cups_listener=cups_listener, selector_cfg=cfg.get("ugreen", {}).get("selector"),
                        table_to_base=_table_to_base(cfg) if cups_listener is not None else None,
                        max_shift_m=cfg.get("ugreen", {}).get("max_spostamento_m", 0.02),
                        zone_path=_zone_path(cfg) if cups_listener is not None else None, **kw),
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
    bus.agents["orchestrator"].adaptive_cfg = cfg.get("adaptive_speed", {})  # V11.2
    return bus


def user_says(bus: MessageBus, text: str, lang: str | None = None) -> Message:
    """lang: lingua rilevata da Whisper (None = la indovina il Conversation Agent)."""
    return bus.send(Message("user", "orchestrator", "user_input", {"text": text, "lang": lang}))
