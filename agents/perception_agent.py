"""Object Perception Agent.

V1/V2: posizione simulata dal file di configurazione (source "config").
V3:    YOLOE sulla foto RGB-D della camera del tavolo in MuJoCo (source "mujoco_yoloe"),
       tramite il perception worker (riusa so101_bere_v4/src/visione.py).
Regola di sicurezza: si sceglie SOLO un bicchiere con acqua, mai vino/succo/vuoto.
V11:   camera VERA UGREEN (posizione_bicchiere_v3 via UDP): intent "select_cup" sceglie il bicchiere
       in base a cosa chiede la persona (vision/cup_selector.py). Solo SCELTA: non muove niente e
       non cambia "find_object" (il ciclo di bevuta usa ancora la scena come prima).
V11.1: con la camera UGREEN anche "find_object" usa la camera vera: bicchiere scelto -> trasformazione
       tavolo -> base (SIMULATA, vision/table_to_base.py) -> posizione per il ciclo MuJoCo.
       "verify_cup" ricontrolla, prima di muovere, che il bicchiere ci sia ancora e non si sia spostato.
"""
from __future__ import annotations

from agents.base import BaseAgent
from protocols.messages import Message


class PerceptionAgent(BaseAgent):
    name = "perception"
    title = "Perception Agent"

    def __init__(self, scene: dict, client=None, min_confidence: float = 0.25, cups_listener=None,
                 selector_cfg: dict | None = None, table_to_base=None, max_shift_m: float = 0.02,
                 zone_path: str | None = None, **kw):
        super().__init__(**kw)
        self.scene = scene
        self.client = client
        self.min_confidence = min_confidence
        self.cups = cups_listener          # V11: CupsUDPListener (camera UGREEN)
        self.selector_cfg = selector_cfg or {}
        self.table_to_base = table_to_base  # V11.1: TableToBase (None = niente ciclo con la camera vera)
        self.awaiting_choice: dict | None = None   # V11.1: "quale bicchiere?" in attesa del numero
        self.max_shift_m = max_shift_m
        from vision.twin_overlay import load_zone          # V11.4: la STESSA mappa della camera v3.4
        self.zone = load_zone(zone_path) if zone_path else None

    def on_select_cup(self, msg: Message) -> Message:
        """V11: payload {"text": frase} oppure {"drink": "liquido_trasparente"|"liquido_scuro"|None, "cup_id": n}."""
        from vision.cup_selector import richiesta_bevanda, seleziona
        if self.cups is None:
            return msg.reply("cup_selection", ok=False, error="camera UGREEN non collegata (manca --ugreen)")
        text = msg.payload.get("text", "")
        drink = msg.payload.get("drink", richiesta_bevanda(text) if text else None)
        snap = self.cups.snapshot()
        sel = seleziona(snap, drink, self.selector_cfg, scelto_id=msg.payload.get("cup_id"))
        sel["snapshot"] = snap
        self.say(f"[{sel['esito']}] {sel['motivo']}")
        return msg.reply("cup_selection", sel, ok=sel["esito"] != "rifiuto",
                         error="" if sel["esito"] != "rifiuto" else sel["motivo"])

    def on_find_object(self, msg: Message) -> Message:
        obj = msg.payload.get("object", "glass")
        self.say(f"Searching for the {obj}.")
        if self.cups is not None and self.table_to_base is not None:      # V11.1: camera UGREEN vera
            return self._from_ugreen(msg)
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

    # ---------------- V11.1: camera UGREEN -> ciclo di bevuta ----------------
    def _cup_payload(self, c: dict, snap: dict) -> dict:
        others = []
        for o in snap.get("bicchieri", []):
            if o.get("id") != c.get("id") and o.get("X_cm") is not None and o.get("eta_s", 0) <= 1.5:
                others.append({"id": o["id"], "contenuto": o.get("contenuto"), "livello": o.get("livello"),
                               "position_m": self.table_to_base.to_base(o["X_cm"], o["Y_cm"])})
        return {"object": "glass", "position_m": self.table_to_base.to_base(c["X_cm"], c["Y_cm"]),
                "confidence": c.get("confidenza"), "source": "ugreen_spill_aruco",
                "cup": {k: c.get(k) for k in ("id", "contenuto", "livello", "X_cm", "Y_cm", "confidenza")},
                "transform": self.table_to_base.meta(), "z_valid": False, "other_cups": others,
                # V11.2: riempimento STIMATO da SPILL (frazione dell'altezza del bicchiere), non misurato in mm
                "level_frac": None if c.get("livello") is None else round(c["livello"] / 100.0, 3),
                "level_source": "stimato_spill",
                "table": self._table_drawing(snap),
                "calibration": (snap.get("calibrazione") or {}).get("stato")}

    def _table_drawing(self, snap: dict) -> dict | None:
        """V11.2: dove disegnare nel gemello i 4 marker e il bordo del tavolo (solo grafica)."""
        cal = snap.get("calibrazione") or {}
        m = cal.get("misure_cm")
        if not m or None in m[:2]:
            return None
        W, D = float(m[0]), float(m[1])
        t = self.table_to_base
        from vision.twin_overlay import build
        cups = [c for c in snap.get("bicchieri", []) if c.get("X_cm") is not None and c.get("eta_s", 0) <= 1.0]
        return {"markers_m": [t.to_base_plane(X, Y) for X, Y in ((0, 0), (W, 0), (0, D), (W, D))],
                "yaw_rad": t.yaw_rad(), "size_cm": [W, D], "marker_cm": 6.0,
                "overlay": build(t, [W, D], self.zone, cups)}           # V11.4: disegno come la camera

    def _from_ugreen(self, msg: Message) -> Message:
        from vision.cup_selector import richiesta_bevanda, seleziona
        text = msg.payload.get("text", "")
        drink = msg.payload.get("drink", richiesta_bevanda(text) if text else None)
        if drink is None and msg.payload.get("cup_id") is None:
            drink = "liquido_trasparente"           # "voglio bere" / "ho sete": il robot porta solo il trasparente
        snap = self.cups.snapshot()
        sel = seleziona(snap, drink, self.selector_cfg, scelto_id=msg.payload.get("cup_id"))
        self.say(f"[{sel['esito']}] {sel['motivo']}")
        if sel["esito"] == "chiedi_conferma":
            self.awaiting_choice = {"drink": drink, "ids": [c.get("id") for c in sel["candidati"]]}
            return msg.reply("object_result", {"needs_choice": True, "candidates": [c.get("id") for c in sel["candidati"]]},
                             ok=False, error="choice needed: " + sel["motivo"])
        self.awaiting_choice = None
        if sel["esito"] != "selezionato":
            return msg.reply("object_result", ok=False, error=sel["motivo"])
        if not sel["movimento_permesso"]:
            return msg.reply("object_result", ok=False,
                             error=f"cup #{sel['bicchiere']['id']} has a dark liquid (maybe hot): not brought to the mouth")
        return msg.reply("object_result", self._cup_payload(sel["bicchiere"], snap))

    def on_verify_cup(self, msg: Message) -> Message:
        """Prima di muovere: lo stesso bicchiere c'è ancora, la calibrazione è valida, non si è spostato."""
        from vision.cup_selector import seleziona
        cid, pos = msg.payload.get("id"), msg.payload.get("position_m")
        snap = self.cups.snapshot() if self.cups is not None else None
        sel = seleziona(snap, msg.payload.get("contenuto"), self.selector_cfg, scelto_id=cid)
        if sel["esito"] != "selezionato":
            return msg.reply("cup_verified", ok=False, error=f"cup #{cid} no longer valid: {sel['motivo']}")
        now = self.table_to_base.to_base(sel["bicchiere"]["X_cm"], sel["bicchiere"]["Y_cm"])
        shift = ((now[0] - pos[0]) ** 2 + (now[1] - pos[1]) ** 2) ** 0.5
        if shift > self.max_shift_m:
            return msg.reply("cup_verified", ok=False,
                             error=f"cup #{cid} moved by {shift * 100:.1f} cm: ask again")
        return msg.reply("cup_verified", {"id": cid, "shift_m": round(shift, 4), "position_m": now})

