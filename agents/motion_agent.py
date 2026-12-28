"""Autonomous Motion Agent (V7: IK vera del SO-101).

Crea i waypoint del compito "porta il bicchiere d'acqua":
  presa laterale dall'alto -> trasporto con il bicchiere DRITTO -> davanti alla bocca (lento)
  -> ritorno -> appoggio -> rilascio -> HOME.
Con la cinematica (V7) ogni punto ha anche i GIUNTI, calcolati con la IK dell'utente
(motion/so101_ik.py): così il Safety Controller controlla limiti e velocità dei giunti.
Senza cinematica (test, dry-run semplice) il piano resta cartesiano, come prima.
"""
from __future__ import annotations

import math

from agents.base import BaseAgent
from protocols.messages import Message


class MotionAgent(BaseAgent):
    name = "motion"
    title = "Motion Agent"

    def __init__(self, robot: dict, kinematics=None, **kw):
        super().__init__(**kw)
        self.kin = kinematics
        self.base = robot["base_position_m"]
        self.reach = robot["max_reach_m"]
        self.lift = robot.get("lift_height_m", 0.08)
        # V7.2: prima di girare verso la persona il bicchiere sale sopra gli altri oggetti del tavolo
        # (la bottiglia è alta 15 cm: nel video V7 il bicchiere trasportato l'ha fatta cadere)
        self.transport_z = robot.get("transport_height_m", 0.23)
        self.serve_offset = robot.get("serve_offset_m", 0.05)        # centro del bicchiere dalla bocca
        self.serve_dz = robot.get("serve_dz_m", -0.03)               # un po' sotto le labbra
        self.near_offset = robot.get("near_mouth_offset_m", 0.08)
        self.pre_offset = robot.get("pre_mouth_offset_m", 0.12)
        self.speed = robot.get("speed_m_s", 0.10)
        self.speed_person = robot.get("speed_near_person_m_s", 0.03)
        self.jspeed = robot.get("joint_speed_rad_s", 0.40)
        self.jspeed_person = robot.get("joint_speed_near_person_rad_s", 0.12)
        self.min_step_s = robot.get("min_step_s", 0.5)
        self.gripper_s = robot.get("gripper_s", 1.0)
        self.free_move_s = robot.get("free_move_s", 3.0)
        self.time_scale = 1.0           # V10: >1 = più lento (robot vero: lerobot.time_scale)
        # V11.2: le durate tengono conto del PICCO del profilo smoothstep (1,5 x la media), così anche la
        # velocità di picco resta sotto le velocità del piano (e quindi sotto i limiti del Safety Controller)
        self.peak = float(robot.get("profile_peak_factor", 1.0))
        self.gripper_speed = robot.get("gripper_speed_rad_s")       # V11.2: None = solo gripper_s
        dr = robot.get("drink", {})
        self.drink = dr.get("enabled", True)
        self.sips = dr.get("sips_deg", [25.0, 32.0])
        self.sips_cfg = list(self.sips)                     # V11.2: angoli di base (config)
        self.water_cfg = dr.get("water", {})
        self.sip_margin_deg = dr.get("sip_margin_deg", 3.0)
        self.sip_step_deg = dr.get("sip_step_deg", 5.0)
        self.tilt0 = dr.get("approach_tilt_deg", 15.0)
        self.far = dr.get("far_m", 0.08)
        self.close = dr.get("close_m", 0.03)
        self.gap = dr.get("gap_m", 0.006)
        self.lip_dz = dr.get("lip_dz_m", -0.002)
        self.hold_s = dr.get("hold_s", 1.6)
        self.contact_speed = dr.get("contact_speed_m_s", 0.01)
        self.tilt_speed = dr.get("tilt_speed_deg_s", 8.0)
        self.H = dr.get("glass_height_m", 0.09)
        self.R = dr.get("glass_radius_m", 0.030)

    # ------------------------------------------------------------------
    def _drink_pose(self, mouth, AB, theta, back):
        """Come posa(theta, back) di so101_bere_v7/src/ciclo_bere.py, nel sistema della base:
        il BORDO del bicchiere (verso la bocca) va in rim = labbro - AB*(back+gap); il bicchiere è
        inclinato di theta verso la persona; -> centro del bicchiere e asse."""
        t = math.radians(theta)
        Z = [0.0, 0.0, 1.0]
        AF = [AB[0], AB[1], 0.0]
        v = [math.cos(t) * Z[i] + math.sin(t) * AF[i] for i in range(3)]          # asse del bicchiere
        n = [AF[i] * math.cos(t) - Z[i] * math.sin(t) for i in range(3)]         # verso il bordo, perpendicolare all'asse
        rim = [mouth[0] - AB[0] * (back + self.gap), mouth[1] - AB[1] * (back + self.gap), mouth[2] + self.lip_dz]
        c = [round(rim[i] - self.H / 2 * v[i] - self.R * n[i], 4) for i in range(3)]
        return c, [round(x, 5) for x in v]

    def sips_for_level(self, level_m, max_tilt_deg):
        """V11.2: angoli dei sorsi dal livello dell'acqua (STIMATO dalla camera).
        Mai oltre il limite del Safety Controller (R12): se non basta, errore PRIMA di muovere."""
        from motion.water import GlassWater
        w = GlassWater(level_m, self.water_cfg.get("rim_m"), self.water_cfg.get("bottom_m"),
                       self.water_cfg.get("radius_m"))
        need = w.tilt_needed_deg()
        first = need + self.sip_margin_deg
        if first > max_tilt_deg:
            return None, (f"water level too low ({level_m * 1000:.0f} mm, estimated): it reaches the lips only at "
                          f"{need:.0f} deg, safety max is {max_tilt_deg:.0f} deg")
        s1 = max(self.sips_cfg[0], first)
        s2 = min(max_tilt_deg, max(self.sips_cfg[-1], s1 + self.sip_step_deg))
        return [round(s1, 1), round(s2, 1)], ""

    def drink_steps(self, mouth, AB) -> list[dict]:
        P = True
        out = []
        def add(name, theta, back, **kw):
            c, v = self._drink_pose(mouth, AB, theta, back)
            out.append({"name": name, "xyz": c, "axis": v, "tilt_deg": theta, "gripper": "close",
                        "near_person": P, **kw})
        add("near_mouth", 0.0, self.far, face="aperta")                     # "apri la bocca"
        for k in range(1, 5):                                                # arriva già inclinato di 15 gradi a 3 cm
            add(f"approach_lip_{k}", self.tilt0 * k / 4, self.far + (self.close - self.far) * k / 4,
                requires_mouth_open=True)
        add("touch_lip_1", self.tilt0, self.close / 2, requires_mouth_open=True, contact=True)
        add("touch_lip", self.tilt0, 0.0, requires_mouth_open=True, contact=True, face="mezza")
        for i, a in enumerate(self.sips, 1):                                  # inclina GIRANDO ATTORNO AL BORDO
            add(f"sip{i}_tilt", a, 0.0, requires_mouth_open=True, contact=True, sip=i)
            add(f"sip{i}_hold", a, 0.0, requires_mouth_open=True, contact=True, sip=i, hold_s=self.hold_s)
            add(f"sip{i}_back", self.tilt0, 0.0, requires_mouth_open=True, contact=True)
        add("detach_lip", self.tilt0, self.close, requires_mouth_open=True)
        add("leave_lip", 0.0, self.far, face="chiusa")                       # la persona chiude la bocca e deglutisce
        return out

    def waypoints(self, glass, mouth) -> list[dict]:
        above = [glass[0], glass[1], glass[2] + self.lift]
        high = [glass[0], glass[1], max(self.transport_z, above[2])]
        h = [mouth[0] - self.base[0], mouth[1] - self.base[1]]
        n = math.hypot(*h) or 1.0
        u = [h[0] / n, h[1] / n]                              # direzione orizzontale base -> bocca
        front = lambda off, dz=self.serve_dz: [round(mouth[0] - off * u[0], 4),
                                               round(mouth[1] - off * u[1], 4),
                                               round(mouth[2] + dz, 4)]
        pre, near, serve = front(self.pre_offset), front(self.near_offset), front(self.serve_offset)
        P = True
        return [
            {"name": "approach_glass", "xyz": above, "gripper": "open"},
            {"name": "descend_glass", "xyz": glass, "gripper": "open"},
            {"name": "grasp_glass", "xyz": glass, "gripper": "close"},
            {"name": "lift_glass", "xyz": above, "gripper": "close"},
            {"name": "lift_high", "xyz": high, "gripper": "close"},
            {"name": "pre_mouth", "xyz": pre, "gripper": "close"},
            *(self.drink_steps(mouth, u + [0.0]) if self.drink else [
                {"name": "near_mouth", "xyz": near, "gripper": "close", "near_person": P},
                {"name": "serve", "xyz": serve, "gripper": "close", "near_person": P},
                {"name": "retreat", "xyz": near, "gripper": "close", "near_person": P}]),
            {"name": "leave_mouth", "xyz": pre, "gripper": "close"},
            {"name": "return_high", "xyz": high, "gripper": "close"},
            {"name": "above_place", "xyz": above, "gripper": "close"},
            {"name": "place_glass", "xyz": glass, "gripper": "close"},
            {"name": "release_glass", "xyz": glass, "gripper": "open"},
            {"name": "clear_glass", "xyz": above, "gripper": "open"},
            {"name": "home", "xyz": None, "gripper": "open"},
        ]

    def on_plan_drink(self, msg: Message) -> Message:
        self.say("Calculating trajectory.")
        glass = msg.payload["glass_m"]
        mouth = msg.payload["mouth_m"]
        self.sips = list(self.sips_cfg)
        sip_note = None
        options = [list(self.sips_cfg)]
        if msg.payload.get("water_level_m") is not None:            # V11.2: livello stimato dalla camera
            sips, err = self.sips_for_level(msg.payload["water_level_m"], msg.payload.get("max_tilt_deg", 40.0))
            if sips is None:
                return msg.reply("plan_result", ok=False, error=err)
            options = self.sip_options(sips)                         # V11.4.2: dal più ricco al più semplice
            self.sips, sip_note = sips, f"sips {sips} deg from estimated water level"
        for label, p in (("glass", glass), ("mouth", mouth)):
            d = math.dist(self.base, p)
            if d > self.reach:
                return msg.reply("plan_result", ok=False,
                                 error=f"{label} out of reach ({d:.3f} m > {self.reach:.3f} m)")
        planner = "cartesian_v1"
        tried = []
        reduced = False
        for k, sips in enumerate(options):
            # V11.4.2: ogni opzione = TUTTA la traiettoria (presa, sorsi, ritorno del bicchiere, HOME) con la IK
            # e gli STESSI limiti articolari; i sorsi non raggiungibili non si "forzano": si prova con meno sorsi
            self.sips = list(sips)
            wps = self.waypoints(glass, mouth)
            if self.kin is None:
                break
            err = self._add_joints(wps)
            if not err:
                planner = "so101_ik_v7"
                reduced = len(sips) < len(options[0])
                break
            tried.append({"sips_deg": list(sips), "error": err})
            sip_fail = " sip" in err or err.startswith("IK cannot reach sip")
            if not sip_fail or k == len(options) - 1:          # errore NON dei sorsi, o finite le opzioni: rifiuto
                if len(tried) > 1:
                    err = f"no executable sip: {err} (tried {[t['sips_deg'] for t in tried]})"
                return msg.reply("plan_result", {"sip_attempts": tried}, ok=False, error=err)
        if self.kin is not None and self.peak != 1.0:
            # V11.2: il primo passo parte da HOME (R15): durata anche dai giunti HOME -> approach,
            # e il Safety Controller controlla anche questo passo (prima nessuno lo controllava)
            from motion.kinematics import HOME, SO101Kinematics
            start = {"name": "start", "xyz": None, "gripper": "open",
                     "joints": SO101Kinematics.as_dict(list(HOME), "open")}
            self._timing([start] + wps)
            wps[0]["from_joints"] = start["joints"]
        else:
            self._timing(wps)
        out = {"waypoints": wps, "planner": planner}
        if sip_note:
            out["sips_deg"], out["sip_note"] = self.sips, sip_note
            out["sip_attempts"] = tried
            if reduced:
                out["sips_reduced"] = True
                out["sip_note"] = (f"only {len(self.sips)} sip at {self.sips} deg: the planned "
                                   f"{options[0]} deg is not reachable by the arm here (IK / joint limits)")
                self.say(f"Only {len(self.sips)} sip is executable ({self.sips[0]:.0f} deg): "
                         f"the second sip is not reachable by the arm here.")
        return msg.reply("plan_result", out)

    def _at_joint_limit(self, q, tol: float = 1e-3) -> str:
        from motion.kinematics import JOINTS
        lo, hi = getattr(self.kin.ik, "lo", None), getattr(self.kin.ik, "hi", None)
        if lo is None or hi is None:
            return ""
        for j, v, a, b in zip(JOINTS, q, lo, hi):
            if v <= a + tol or v >= b - tol:
                return j
        return ""

    def sip_options(self, sips: list[float]) -> list[list[float]]:
        """V11.4.2: piani di sorsi da provare, in ordine. Il primo sorso NON scende mai sotto l'angolo
        che serve al livello d'acqua (+ margine): se non è raggiungibile, nessun sorso è possibile.
        1) i 2 sorsi calcolati; 2) 2 sorsi con il secondo più vicino al primo; 3) 1 solo sorso."""
        out = [list(sips)]
        if len(sips) >= 2:
            s1, s2 = sips[0], sips[-1]
            mid = round(s1 + (s2 - s1) / 2, 1)
            if mid - s1 >= 2.0:
                out.append([s1, mid])
            out.append([s1])
        return out

    # ------------------------------------------------------------------
    def _add_joints(self, wps: list[dict], q_start=None, holding_start: bool = False) -> str:
        """IK punto per punto, con continuità. Bicchiere dritto dalla presa al rilascio.
        V9.1: q_start / holding_start = si parte da dove il braccio è adesso (ritorno sicuro)."""
        from motion.kinematics import HOME, SO101Kinematics
        q, holding = q_start, holding_start
        self.kin.release()
        if holding_start:
            self.kin.remember_grasp(q_start)
        for wp in wps:
            if wp.get("joints"):                       # V9.1: giunti già dati (es. aprire la pinza da fermo)
                q = [wp["joints"][j] for j in ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll")]
                continue
            if wp["xyz"] is None:
                q = HOME
            elif wp.get("axis") is not None and holding:
                q, err, dev = self.kin.solve_axis(wp["xyz"], wp["axis"], q)     # bevuta: asse inclinato voluto
                if err > self.kin.max_error or dev > 3.0:
                    return (f"IK cannot reach {wp['name']} ({err * 1000:.1f} mm, axis {dev:.1f} deg): "
                            f"tilt {wp.get('tilt_deg')} deg not possible here")
                # V11.4.2: una soluzione "appoggiata" al limite articolare (quello già ridotto del margine del
                # Safety Controller) non è eseguibile: la consideriamo NON raggiungibile (limiti NON allargati)
                at = self._at_joint_limit(q)
                if at:
                    return (f"IK cannot reach {wp['name']}: joint {at} at its limit, "
                            f"tilt {wp.get('tilt_deg')} deg not possible here")
                wp["ik_error_mm"] = round(err * 1000, 2)
            else:
                q, err, tilt = self.kin.solve(wp["xyz"], q0=q, upright=holding)
                if err > self.kin.max_error:
                    return f"IK cannot reach {wp['name']} ({err * 1000:.1f} mm > {self.kin.max_error * 1000:.0f} mm)"
                if holding and tilt > 5.0:
                    return f"IK: glass would tilt {tilt:.0f} deg at {wp['name']}"
                wp["ik_error_mm"] = round(err * 1000, 2)
            if wp["name"] == "grasp_glass":
                self.kin.remember_grasp(q)
                holding = True
            wp["joints"] = SO101Kinematics.as_dict(q, wp["gripper"])
            if wp["name"] == "release_glass":
                holding = False
                self.kin.release()
        return ""

    # ------------------------------------------------------------------
    def on_plan_recover(self, msg: Message) -> Message:
        """V9.1 RITORNO SICURO dopo uno stop a metà. Si parte da dove il braccio è DAVVERO:
        con il bicchiere in mano: 1) raddrizza piano, 2) si allontana dal viso (9 cm, lento),
        3) sale all'altezza di trasporto, poi lo rimette al suo posto e torna a casa;
        senza bicchiere: apre la pinza, sale di 5 cm, torna a casa."""
        import numpy as np
        from motion.kinematics import SO101Kinematics
        if self.kin is None:
            return msg.reply("plan_result", ok=False, error="safe return needs the IK (--ik)")
        self.say("Planning the safe return.")
        st = msg.payload["state"]
        place, mouth = msg.payload.get("place_m"), msg.payload.get("mouth_m")
        q0 = list(st["joints"])
        grip_now = "open" if st.get("gripper", 0.0) > 0.5 else "close"
        holding = bool(st.get("holding"))
        r3 = lambda v: [round(float(x), 4) for x in v]
        if holding:
            if place is None:
                return msg.reply("plan_result", ok=False, error="glass in hand but its place is unknown")
            c = self.kin.to_base(st["glass_center_world"])
            near = mouth is not None and math.dist(c, mouth) < 0.25
            # verso la BASE del robot (orizzontale): sempre raggiungibile e, vicino alla bocca, lontano dal viso
            w = np.array([self.base[0] - c[0], self.base[1] - c[1]])
            r = float(np.linalg.norm(w)) or 1.0
            w = w / r
            back = min(0.09, max(0.0, r - 0.15))                     # non più vicino di 15 cm alla base
            p_up = [c[0] + 0.01 * w[0], c[1] + 0.01 * w[1], c[2]]
            p_back = [c[0] + back * w[0], c[1] + back * w[1], c[2]]
            p_high = [p_back[0], p_back[1], max(self.transport_z, c[2])]
            above = [place[0], place[1], place[2] + self.lift]
            high = [place[0], place[1], max(self.transport_z, above[2])]
            start = {"name": "start", "xyz": r3(c), "tilt_deg": st.get("glass_tilt_deg", 0.0), "near_person": near,
                     "gripper": "close", "joints": SO101Kinematics.as_dict(q0, "close")}
            wps = [
                {"name": "recover_upright", "xyz": r3(p_up), "tilt_deg": 0.0, "gripper": "close",
                 "near_person": near, "retreat": True, "leaving_lip": True, "carry_from_start": True},
                *([{"name": "recover_back", "xyz": r3(p_back), "gripper": "close", "near_person": near,
                    "retreat": True}] if near and back > 0.02 else []),
                {"name": "recover_up", "xyz": r3(p_high if near else [p_up[0], p_up[1], max(self.transport_z, c[2])]),
                 "gripper": "close", "retreat": True},
                {"name": "return_high", "xyz": high, "gripper": "close"},
                {"name": "above_place", "xyz": above, "gripper": "close"},
                {"name": "place_glass", "xyz": place, "gripper": "close"},
                {"name": "release_glass", "xyz": place, "gripper": "open"},
                {"name": "clear_glass", "xyz": above, "gripper": "open"},
                {"name": "home", "xyz": None, "gripper": "open"},
            ]
        else:
            pf = self.kin.to_base(st["free_point_world"])
            start = {"name": "start", "xyz": r3(pf), "gripper": grip_now, "joints": SO101Kinematics.as_dict(q0, grip_now)}
            wps = [
                {"name": "recover_open", "xyz": r3(pf), "gripper": "open", "retreat": True,
                 "joints": SO101Kinematics.as_dict(q0, "open")},
                {"name": "recover_up", "xyz": r3([pf[0], pf[1], pf[2] + 0.05]), "gripper": "open", "retreat": True},
                {"name": "home", "xyz": None, "gripper": "open"},
            ]
        err = self._add_joints(wps, q_start=q0, holding_start=holding)
        if err:
            return msg.reply("plan_result", ok=False, error=err)
        self._timing([start] + wps)
        return msg.reply("plan_result", {"waypoints": wps, "planner": "safe_return_v9_1"})

    def _timing(self, wps: list[dict]) -> None:
        """Durata di ogni passo: dalla distanza, dai giunti e dalla pinza; più lenta vicino alla persona."""
        prev = None
        for wp in wps:
            if prev is None:
                wp["duration_s"] = round(self.free_move_s * self.time_scale, 2)
                prev = wp
                continue
            near = prev.get("near_person") or wp.get("near_person")
            t = self.min_step_s
            pk = self.peak
            if prev.get("xyz") is not None and wp.get("xyz") is not None:
                t = max(t, math.dist(prev["xyz"], wp["xyz"]) * pk / (self.speed_person if near else self.speed))
            else:
                t = max(t, self.free_move_s)
            if prev.get("joints") and wp.get("joints"):
                dq = max(abs(wp["joints"][j] - prev["joints"][j]) for j in wp["joints"] if j != "gripper")
                t = max(t, dq * pk / (self.jspeed_person if near else self.jspeed))
                if self.gripper_speed and "gripper" in wp["joints"] and "gripper" in prev["joints"]:
                    t = max(t, abs(wp["joints"]["gripper"] - prev["joints"]["gripper"]) * pk / self.gripper_speed)
            if prev.get("gripper") != wp.get("gripper"):
                t = max(t, self.gripper_s)
            if wp.get("contact") and prev.get("xyz") and wp.get("xyz"):
                t = max(t, math.dist(prev["xyz"], wp["xyz"]) * pk / self.contact_speed)    # sul labbro: lentissimo
            if "tilt_deg" in wp:
                t = max(t, abs(wp["tilt_deg"] - prev.get("tilt_deg", 0.0)) / self.tilt_speed)
            t = max(t, wp.get("hold_s", 0.0))
            wp["duration_s"] = round(t * self.time_scale + 0.005, 2)
            prev = wp
