"""Safety Controller (V6.1) — INDIPENDENTE dagli agenti AI.

Non è un agente sul bus e non è uno strumento dell'LLM: l'LLM non lo può chiamare,
spegnere o sbloccare. Lo usano l'Orchestrator (prima di ogni compito e di ogni piano)
e l'Execution Agent (ultima barriera, PRIMA DI OGNI SINGOLO PASSO del movimento).

Regole (ognuna ha i suoi test in tests/test_v6_safety.py):
  R1  Emergency stop deterministico: parole di stop (anche simili: "pasta" -> "basta"),
      tasto 's'. Lo stop BLOCCA il robot finché la PERSONA non dice "riprendi".
  R2  Joint limits: limiti veri del SO-101 meno un margine (quando il piano ha i giunti).
  R3  Workspace limits: portata massima e altezza minima/massima.
  R4  Velocity limits: velocità cartesiana e dei giunti, più lenta vicino alla persona.
  R5  Watchdog e timeout: ogni passo e tutto il movimento hanno un tempo massimo.
  R6  Coordinate valide e calibrate: numeri finiti, 3 valori; bocca calibrata per il robot vero.
  R7  Perdita del tracking: vicino alla persona, ogni passo richiede il tracking della bocca valido.
  R8  Collisioni: controllate dal backend se le supporta; un robot vero senza controllo -> rifiuto.
  R9  Conferma dell'utente: il piano approvato si esegue solo dopo un "sì" (entro un tempo massimo).
  R10 Comandi non autorizzati: si esegue solo un piano approvato (impronta SHA-1),
      mandato dall'Orchestrator; nessuno strumento LLM può eseguire o sbloccare.
  R11 Logging: ogni decisione in memoria e su file JSONL (logs/safety_*.jsonl).
  R12 Inclinazione (V8, bevuta): mai oltre max_tilt_deg; inclinato (> 5 gradi) SOLO vicino alla persona.
  R13 Bocca aperta (V8): i passi che vanno sul labbro partono SOLO se la bocca risulta aperta.
  R16 Stadi del robot vero (V10): "senza_persona" (bocca simulata, nessuno davanti) -> "manichino"
      -> "persona" (solo dopo almeno min_mannequin_cycles cicli riusciti sul manichino, registrati nel log).
  R15 Posizione di partenza (V9): un nuovo compito parte SOLO se il braccio è a casa, a mani vuote
      (dopo uno stop a metà il braccio può essere vicino al viso con il bicchiere in mano).
  R14 Contatto (V8): sul labbro velocità <= max_contact_m_s; nella fisica il labbro non deve essere
      schiacciato oltre max_lip_compression_m e nient'altro del viso deve essere toccato.
  +   Cooldown: niente secondo compito per errore subito dopo uno finito.

ATTENZIONE: queste regole sono controlli SOFTWARE verificati con test automatici e con il
backend dry-run. NON rendono il sistema sicuro vicino a una persona: servono validazione
fisica, arresto d'emergenza HARDWARE e prove su manichino prima di qualunque uso reale.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from pathlib import Path

STOP_WORDS = {
    "stop", "halt", "basta", "ferma", "fermati", "fermo", "alt",
    "arrête", "arrete", "arrêtez", "arretez", "stopp",
    "قف", "توقف", "وقف",
    # V9.0.5: Whisper a volte scrive "basta"/"stop" con un altro alfabeto (provato sul PC: "Баста!" [ru])
    "баста", "стоп",
}
STOP_SUBSTRINGS = ("バスタ", "ストップ")     # giapponese: niente spazi fra le parole ("バスターのニバスター")
RECOVER_WORDS = {"torna", "ritorna", "rientra", "home", "maison", "rentre", "ارجع", "رجوع"}   # V9.1
RESUME_WORDS = {"riprendi", "riparti", "continua", "resume", "continue", "reprends", "reprendre",
                "استمر", "تابع"}
YES_WORDS = {"sì", "si", "certo", "ok", "okay", "confermo", "conferma", "procedi", "vai", "volentieri",
             "yes", "yeah", "sure", "confirm", "oui", "d'accord", "نعم", "ايوه", "أيوه", "naam"}
NO_WORDS = {"no", "non", "dopo", "aspetta", "annulla", "nope", "later", "cancel", "pas", "annuler",
            "لا", "la"}
EXPLICIT_WORDS = {"acqua", "bere", "bevo", "sete", "portami", "bicchiere", "ancora",
                  "water", "drink", "thirsty", "glass", "again", "eau", "boire", "soif", "verre", "encore",
                  "ماء", "الماء", "اشرب", "أشرب", "عطشان", "كأس", "atshan"}


def tokenize(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def levenshtein(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def is_stop(text: str) -> bool:
    """R1: parola di stop esatta, oppure SIMILE (1 lettera di differenza) se lunga almeno 4 lettere."""
    if any(x in text for x in STOP_SUBSTRINGS):
        return True
    for w in tokenize(text):
        if w in STOP_WORDS:
            return True
        if len(w) >= 4 and any(len(s) >= 4 and abs(len(s) - len(w)) <= 1 and levenshtein(w, s) <= 1
                               for s in STOP_WORDS):
            return True
    return False


def is_recover(text: str) -> bool:
    """V9.1: "torna a casa" = ritorno sicuro (mai se nella frase c'è anche una parola di stop)."""
    return bool(tokenize(text) & RECOVER_WORDS) and not is_stop(text)


def is_resume(text: str) -> bool:
    return bool(tokenize(text) & RESUME_WORDS)


def is_yes(text: str) -> bool:
    w = tokenize(text)
    return bool(w & YES_WORDS) and not (w & NO_WORDS)


def is_no(text: str) -> bool:
    return bool(tokenize(text) & NO_WORDS)


def is_explicit_request(text: str) -> bool:
    return bool(tokenize(text) & EXPLICIT_WORDS)


def plan_digest(waypoints: list[dict]) -> str:
    return hashlib.sha1(json.dumps(waypoints, sort_keys=True).encode()).hexdigest()


def valid_point(p) -> bool:
    """R6: 3 numeri finiti."""
    return (isinstance(p, (list, tuple)) and len(p) == 3
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in p))


class SafetyController:
    def __init__(self, cfg: dict | None = None, clock=time.time, log_path: Path | None = None):
        c = cfg or {}
        ws = c.get("workspace", {})
        self.max_reach = ws.get("max_reach_m", 0.45)
        self.z_min = ws.get("z_min_m", 0.0)
        self.z_max = ws.get("z_max_m", 0.45)
        self.joint_limits = c.get("joint_limits_rad", {})
        self.margin = c.get("joint_margin_rad", 0.05)
        v = c.get("velocity", {})
        self.v_lin = v.get("max_linear_m_s", 0.15)
        self.v_lin_person = v.get("max_linear_near_person_m_s", 0.05)
        self.v_joint = v.get("max_joint_rad_s", 0.52)            # ~30 gradi/s
        self.v_joint_person = v.get("max_joint_near_person_rad_s", 0.14)   # ~8 gradi/s
        self.v_gripper = v.get("max_gripper_rad_s", 1.2)
        self.v_contact = v.get("max_contact_m_s", 0.015)
        # V11.2: i limiti valgono per la velocità di PICCO. L'esecuzione usa un profilo smoothstep
        # (s = 3u^2 - 2u^3): il picco è 1,5 volte la media del passo. Prima si controllava la media
        # (trovato il 25/12 misurando la traiettoria: 0,60 rad/s con limite 0,52). 1.0 = vecchio controllo.
        self.peak = float(v.get("profile_peak_factor", 1.0))
        dr = c.get("drink", {})
        self.max_tilt = dr.get("max_tilt_deg", 40.0)
        w = c.get("watchdog", {})
        self.step_factor = w.get("step_timeout_factor", 2.0)
        self.step_margin = w.get("step_timeout_margin_s", 2.0)
        self.task_max_s = w.get("task_max_s", 120.0)
        self.require_confirmation = c.get("require_confirmation", True)
        self.confirm_timeout_s = c.get("confirmation_timeout_s", 20.0)
        self.cooldown_s = c.get("cooldown_s", 30.0)
        self.clock = clock
        self.log_path = Path(log_path) if log_path else None
        self.tracking_probe = None       # funzione () -> (ok, motivo), data dallo Human Tracking Agent
        self.mouth_probe = None          # funzione () -> (aperta, motivo)  (R13)
        self.latched = False
        self.latch_reason = ""
        self.last_done = None
        self.task_deadline = None
        self.events: list[dict] = []
        self.exec_clock = clock

    # ---------------- R11 logging ----------------
    def _log(self, rule: str, ok: bool, detail: str = "") -> None:
        e = {"t": round(self.clock(), 3), "rule": rule, "ok": ok, "detail": detail}
        self.events.append(e)
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")

    # ---------------- R1 stop / sblocco ----------------
    def estop(self, reason: str = "stop requested") -> None:
        self.latched, self.latch_reason = True, reason
        self._log("R1_estop", True, reason)

    def reset(self) -> None:
        """Solo da una frase della persona ("riprendi") o dalla tastiera. MAI dall'LLM."""
        self.latched, self.latch_reason = False, ""
        self._log("R1_reset", True)

    # ---------------- cooldown ----------------
    def task_allowed(self, explicit: bool) -> tuple[bool, str]:
        if self.latched:
            self._log("R1_latched", False, "task refused")
            return False, "emergency stop active: say 'riprendi' to continue"
        if self.last_done is not None and not explicit:
            dt = self.clock() - self.last_done
            if dt < self.cooldown_s:
                self._log("cooldown", False, f"{dt:.0f}s")
                return False, f"task just completed {dt:.0f} s ago: ask explicitly to drink again"
        self._log("task", True)
        return True, ""

    def check_stage(self, backend, mouth: dict, stage: str, cycles_log=None, min_cycles: int = 5) -> tuple[bool, str]:
        """R16 (V10). Vale solo per il robot VERO che si muove (non per il finto, non per la sola lettura)."""
        if getattr(backend, "name", "") != "lerobot" or not getattr(backend, "move", False) \
                or getattr(backend, "fake", False):
            return True, ""
        src = mouth.get("source", "")
        if stage == "senza_persona":
            if src != "simulated":
                self._log("R16_stage", False, f"senza_persona with mouth from {src}")
                return False, "stage 'senza_persona': use the simulated mouth (--sim), nobody in front of the robot"
        elif stage == "manichino":
            pass
        elif stage == "persona":
            n = 0
            if cycles_log is not None and Path(cycles_log).exists():
                import json as _j
                for line in Path(cycles_log).read_text().splitlines():
                    try:
                        r = _j.loads(line)
                    except ValueError:
                        continue
                    n += int(r.get("stage") == "manichino" and r.get("ok") is True)
            if n < min_cycles:
                self._log("R16_stage", False, f"persona with {n}/{min_cycles} mannequin cycles")
                return False, f"stage 'persona' needs {min_cycles} successful mannequin cycles first ({n} done)"
        else:
            return False, f"unknown stage '{stage}'"
        self._log("R16_stage", True, stage)
        return True, ""

    def check_start_pose(self, backend) -> tuple[bool, str]:
        """R15. Il dry-run non ha una posizione vera: niente controllo."""
        at_home = getattr(backend, "at_home", None)
        if at_home is None:
            return True, ""
        try:
            home = at_home()
        except Exception as exc:                 # V10: robot vero non leggibile -> niente movimento
            self._log("R15_start_pose", False, f"robot not readable: {exc}")
            return False, f"robot not readable: {exc}"
        if not home:
            self._log("R15_start_pose", False, "robot not at home")
            return False, "robot not at home after a stop: safe return needed before a new task"
        return True, ""

    def task_done(self) -> None:
        self.last_done = self.clock()

    # ---------------- R6 coordinate e calibrazione ----------------
    def check_target(self, name: str, pos) -> tuple[bool, str]:
        if not valid_point(pos):
            self._log("R6_coordinates", False, f"{name}: {pos!r}")
            return False, f"invalid {name} coordinates: {pos!r}"
        return True, ""

    # ---------------- R17 (V11.1) posizione dalla camera vera ----------------
    def check_vision_transform(self, transform: dict, backend_name: str) -> tuple[bool, str]:
        """La trasformazione tavolo->base "simulata" è decisa da noi: vale solo in simulazione/dry-run.
        Con un backend fisico serve una calibrazione vera ("fisica_calibrata")."""
        tipo = (transform or {}).get("tipo")
        if tipo == "simulata" and backend_name not in ("dry_run", "mujoco"):
            self._log("R17_vision_transform", False, f"{tipo} with {backend_name}")
            return False, "table->robot transform is SIMULATED: not allowed with a physical robot (calibrate first)"
        if tipo not in ("simulata", "fisica_calibrata"):
            self._log("R17_vision_transform", False, str(tipo))
            return False, f"unknown table->robot transform type: {tipo!r}"
        self._log("R17_vision_transform", True, f"{tipo} / {backend_name}")
        return True, ""

    def check_mouth(self, mouth: dict, backend_name: str) -> tuple[bool, str]:
        ok, why = self.check_target("mouth", mouth.get("position_m"))
        if not ok:
            return ok, why
        if not mouth.get("calibrated", True) and backend_name != "dry_run":
            self._log("R6_calibration", False, backend_name)
            return False, "webcam not calibrated: only dry-run is allowed"
        return True, ""

    # ---------------- R2 R3 R4 R6 piano ----------------
    def check_plan(self, waypoints: list[dict]) -> tuple[bool, str, str]:
        if self.latched:
            return self._reject("R1_latched", "emergency stop active")
        prev = None
        for wp in waypoints:
            p = wp.get("xyz")
            if p is not None:
                if not valid_point(p):
                    return self._reject("R6_coordinates", f"{wp.get('name')}: invalid point {p!r}")
                d = math.sqrt(sum(v * v for v in p))
                if d > self.max_reach:
                    return self._reject("R3_workspace", f"{wp['name']}: out of workspace ({d:.3f} m > {self.max_reach} m)")
                if not (self.z_min <= p[2] <= self.z_max):
                    return self._reject("R3_workspace", f"{wp['name']}: height {p[2]:.3f} m outside "
                                                        f"[{self.z_min}, {self.z_max}] m")
            for j, q in (wp.get("joints") or {}).items():
                if j not in self.joint_limits:
                    return self._reject("R2_joints", f"{wp['name']}: unknown joint '{j}'")
                lo, hi = self.joint_limits[j]
                if not (lo + self.margin <= q <= hi - self.margin):
                    return self._reject("R2_joints", f"{wp['name']}: joint {j}={q:.3f} rad outside limits "
                                                     f"[{lo + self.margin:.3f}, {hi - self.margin:.3f}]")
            tilt = wp.get("tilt_deg")
            if tilt is not None:
                if tilt > self.max_tilt:
                    return self._reject("R12_tilt", f"{wp['name']}: tilt {tilt:.0f} deg > {self.max_tilt:.0f} deg")
                if tilt > 5.0 and not wp.get("near_person"):
                    return self._reject("R12_tilt", f"{wp['name']}: glass tilted {tilt:.0f} deg away from the person")
            if prev is not None:
                ok, why = self._check_speed(prev, wp)
                if not ok:
                    return self._reject("R4_velocity", why)
            elif wp.get("from_joints"):                    # V11.2: anche il primo passo (da HOME)
                ok, why = self._check_speed({"name": "start", "xyz": None, "joints": wp["from_joints"]}, wp)
                if not ok:
                    return self._reject("R4_velocity", why)
            prev = wp
        token = plan_digest(waypoints)
        self._log("plan", True, token[:8])
        return True, "", token

    def _check_speed(self, a: dict, b: dict) -> tuple[bool, str]:
        dt = b.get("duration_s")
        if not isinstance(dt, (int, float)) or dt <= 0:
            return False, f"{b['name']}: missing or invalid duration_s"
        near = bool(a.get("near_person") or b.get("near_person"))
        if a.get("xyz") is not None and b.get("xyz") is not None:
            v = math.dist(a["xyz"], b["xyz"]) / dt * self.peak
            lim = self.v_lin_person if near else self.v_lin
            if b.get("contact"):
                lim = min(lim, self.v_contact)                       # R14: sul labbro
            if v > lim + 1e-9:
                return False, (f"{b['name']}: {'peak ' if self.peak != 1 else ''}linear speed {v:.3f} m/s > {lim} m/s"
                               + (" (near person)" if near else ""))
        qa, qb = a.get("joints") or {}, b.get("joints") or {}
        for j in qa.keys() & qb.keys():
            w = abs(qb[j] - qa[j]) / dt * self.peak
            lim = self.v_gripper if j == "gripper" else (self.v_joint_person if near else self.v_joint)
            if w > lim + 1e-9:
                return False, f"{b['name']}: {'peak ' if self.peak != 1 else ''}joint {j} speed {w:.3f} rad/s > {lim} rad/s"
        return True, ""

    def _reject(self, rule: str, reason: str) -> tuple[bool, str, str]:
        self._log(rule, False, reason)
        return False, reason, ""

    # ---------------- R8 collisioni ----------------
    def check_collisions(self, backend, waypoints: list[dict]) -> tuple[bool, str]:
        if getattr(backend, "supports_collision_check", False):
            if hasattr(backend, "sweep"):
                try:
                    res = backend.sweep(waypoints)
                except Exception as exc:         # V10: lettura del robot vero fallita
                    self._log("R8_collision", False, f"sweep failed: {exc}")
                    return False, f"collision check failed (robot not readable): {exc}"
                hits, paths = res.get("collisions", []), res.get("tip_path_m", {})
            else:
                hits, paths = backend.check_collisions(waypoints), {}
            if hits:
                self._log("R8_collision", False, "; ".join(hits[:3]))
                return False, f"collision predicted: {hits[0]}"
            # R4 sul percorso VERO della pinza (non solo la linea retta tra due punti)
            prev = None
            for wp in waypoints:
                L, dt = paths.get(wp["name"]), wp.get("duration_s")
                if L is not None and dt:
                    near = bool(wp.get("near_person") or (prev or {}).get("near_person"))
                    lim = self.v_lin_person if near else self.v_lin
                    if L / dt > lim + 1e-9:
                        self._log("R4_velocity", False, f"{wp['name']} path {L:.3f} m in {dt} s")
                        return False, (f"{wp['name']}: real gripper speed {L / dt:.3f} m/s > {lim} m/s"
                                       + (" (near person)" if near else ""))
                prev = wp
            self._log("R8_collision", True, "checked by backend")
            return True, ""
        if backend.name == "dry_run":
            self._log("R8_collision", True, "not available in dry-run (nothing moves)")
            return True, ""
        self._log("R8_collision", False, f"{backend.name}: no collision check")
        return False, f"backend '{backend.name}' has no collision check: refusing to move"

    # ---------------- R9 conferma ----------------
    def confirmation_valid(self, created_at: float) -> tuple[bool, str]:
        age = self.clock() - created_at
        if age > self.confirm_timeout_s:
            self._log("R9_confirmation", False, f"expired after {age:.0f}s")
            return False, f"confirmation expired ({age:.0f} s > {self.confirm_timeout_s:.0f} s): ask again"
        self._log("R9_confirmation", True)
        return True, ""

    # ---------------- R10 + R5 + R7 esecuzione ----------------
    def verify(self, waypoints: list[dict], token: str | None, sender: str = "orchestrator",
               exec_clock=None) -> tuple[bool, str]:
        """Prima del movimento: solo l'Orchestrator, solo un piano approvato e identico."""
        if sender != "orchestrator":
            self._log("R10_unauthorized", False, f"sender '{sender}'")
            return False, f"unauthorized sender '{sender}'"
        if self.latched:
            return False, "emergency stop active"
        if not token or token != plan_digest(waypoints):
            self._log("R10_unauthorized", False, "token")
            return False, "plan not approved by the safety controller"
        # R5: un simulatore misura il TEMPO SIMULATO (una simulazione lenta non è un guasto);
        # un robot vero usa l'orologio reale
        self.exec_clock = exec_clock or self.clock
        total = sum(float(w.get("duration_s") or 0) for w in waypoints)
        self.task_deadline = self.exec_clock() + min(self.task_max_s, total * self.step_factor + 10.0)
        self._log("R10_verify", True)
        return True, ""

    def step_ok(self, wp: dict) -> tuple[bool, str]:
        """PRIMA DI OGNI PASSO: stop, watchdog del compito, tracking vicino alla persona."""
        if self.latched:
            return False, "emergency stop active"
        if self.task_deadline is not None and self.exec_clock() > self.task_deadline:
            self.estop("watchdog: task took too long")
            return False, "watchdog: task took too long"
        if wp.get("requires_mouth_open") and self.mouth_probe is not None:
            ok, why = self.mouth_probe()
            if not ok:
                self.estop(f"mouth not open: {why}")
                self._log("R13_mouth_open", False, why)
                return False, f"mouth not open, not touching the lips: {why}"
        if wp.get("near_person") and wp.get("retreat") and self.tracking_probe is not None:
            ok, why = self.tracking_probe()
            if not ok:                       # V9.1: ALLONTANARSI è più sicuro che restare fermo vicino al viso
                self._log("R7_tracking", True, f"retreat step {wp['name']} allowed without tracking: {why}")
            return True, ""
        if wp.get("near_person") and self.tracking_probe is not None:
            ok, why = self.tracking_probe()
            if not ok:
                self.estop(f"tracking lost: {why}")
                self._log("R7_tracking", False, why)
                return False, f"tracking lost near the person: {why}"
        return True, ""

    def step_timeout(self, wp: dict) -> float:
        return float(wp.get("duration_s") or 1.0) * self.step_factor + self.step_margin

    def step_finished(self, wp: dict, elapsed: float) -> tuple[bool, str]:
        lim = self.step_timeout(wp)
        if elapsed > lim:
            self.estop(f"step timeout: {wp['name']}")
            self._log("R5_timeout", False, f"{wp['name']} {elapsed:.1f}s > {lim:.1f}s")
            return False, f"step '{wp['name']}' timeout ({elapsed:.1f} s > {lim:.1f} s)"
        return True, ""
