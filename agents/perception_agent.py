"""Object Perception Agent.

V1/V2: posizione simulata dal file di configurazione (source "config").
V3:    YOLOE sulla foto RGB-D della camera del tavolo in MuJoCo (source "mujoco_yoloe"),
       tramite il perception worker (riusa so101_bere_v4/src/visione.py).
Regola di sicurezza: si sceglie SOLO un bicchiere con acqua, mai vino/succo/vuoto.
"""
from __future__ import annotations

from agents.base import BaseAgent
from protocols.messages import Message


class PerceptionAgent(BaseAgent):
    name = "perception"
    title = "Perception Agent"

    def __init__(self, scene: dict, client=None, min_confidence: float = 0.25, **kw):
        super().__init__(**kw)
        self.scene = scene
        self.client = client
        self.min_confidence = min_confidence

    def on_find_object(self, msg: Message) -> Message:
        obj = msg.payload.get("object", "glass")
        self.say(f"Searching for the {obj}.")
        if self.client is None:
            return self._from_config(msg, obj)
        return self._from_camera(msg, obj)

    def on_describe_scene(self, msg: Message) -> Message:
        """Tutti gli oggetti visti, senza scegliere niente (per le domande dell'utente)."""
        if self.client is None:
            objs = [{"label": "water" if k == "glass" else k, "confidence": v.get("confidence", 1.0),
                     "position_m": v["position_m"]} for k, v in self.scene.get("objects", {}).items()]
            return msg.reply("scene", {"objects": objs, "source": "simulated"})
        try:
            snap = self.client.snapshot(msg.task_id)
        except Exception as exc:
            return msg.reply("scene", ok=False, error=f"camera/YOLOE error: {exc}")
        objs = [{"label": o.get("label"), "confidence": o.get("confidence"), "position_m": o.get("position_m")}
                for o in snap.get("objects", [])]
        return msg.reply("scene", {"objects": objs, "source": snap.get("source")})

    def _from_config(self, msg: Message, obj: str) -> Message:
        found = self.scene.get("objects", {}).get(obj)
        if not found:
            return msg.reply("object_result", ok=False, error=f"{obj} not found")
        return msg.reply("object_result", {
            "object": obj,
            "position_m": found["position_m"],
            "confidence": found.get("confidence", 1.0),
            "source": "simulated",
        })

    def _from_camera(self, msg: Message, obj: str) -> Message:
        try:
            snap = self.client.snapshot(msg.task_id)
        except Exception as exc:
            return msg.reply("object_result", ok=False, error=f"camera/YOLOE error: {exc}")
        seen = snap.get("objects", [])
        water = [o for o in seen if o.get("content") == "acqua"
                 and o.get("confidence", 0) >= self.min_confidence]
        if not water:
            kinds = ", ".join(sorted({o.get("label", "?") for o in seen})) or "nothing"
            return msg.reply("object_result", ok=False,
                             error=f"no glass of water found (seen: {kinds})")
        best = max(water, key=lambda o: o["confidence"])
        err = best.get("error_mm")
        self.say(f"Glass of water found (confidence {best['confidence']:.2f}"
                 + (f", error {err:.1f} mm)." if err is not None else ")."))
        return msg.reply("object_result", {
            "object": obj,
            "position_m": best["position_m"],
            "confidence": best["confidence"],
            "error_mm": err,
            "source": snap.get("source"),
            "image": snap.get("image"),
            "all_objects": [{k: o.get(k) for k in ("label", "confidence", "error_mm")} for o in seen],
        })
