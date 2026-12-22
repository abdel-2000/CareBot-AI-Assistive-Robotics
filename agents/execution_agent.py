"""Robot Execution Agent (V6.1).

Non sa QUALE robot comanda: passa i waypoint a un "backend", UNO ALLA VOLTA.
Ultima barriera di sicurezza:
  - accetta solo un piano dell'Orchestrator, approvato e identico (gettone SHA-1);
  - PRIMA di ogni passo chiede al Safety Controller: stop? watchdog? tracking vicino alla persona?
  - DOPO ogni passo controlla il timeout;
  - a qualunque problema: stop del backend e blocco.
V1-V6: backend dry-run. V8 MuJoCo, V9 Cyberwave, V10 LeRobot.
"""
from __future__ import annotations

from agents.base import BaseAgent
from backends.base import RobotBackend
from protocols.messages import Message


class ExecutionAgent(BaseAgent):
    name = "execution"
    title = "Robot Execution Agent"

    def __init__(self, backend: RobotBackend, safety=None, **kw):
        super().__init__(**kw)
        self.backend = backend
        self.safety = safety
        self.monitor = None        # V9: StopMonitor (tastiera / voce) attivo SOLO mentre il braccio si muove

    def on_execute(self, msg: Message) -> Message:
        if self.safety is None:
            return msg.reply("execution_result", ok=False, error="no safety controller: refusing to move")
        waypoints = msg.payload.get("waypoints", [])
        clock = getattr(self.backend, "clock", None)      # MuJoCo: tempo simulato; robot vero: orologio reale
        ok, why = self.safety.verify(waypoints, msg.payload.get("safety_token"), sender=msg.sender,
                                     exec_clock=clock)
        if not ok:
            return msg.reply("execution_result", ok=False, error=why)
        water = getattr(self.backend, "water", None)
        if water is not None and any(w.get("sip") for w in waypoints):
            water.new_task()              # V9.1: i sorsi si contano per ogni bevuta
        if getattr(self.backend, "stopped", False) and hasattr(self.backend, "rearm"):
            self.backend.rearm()          # V9.1: piano nuovo, approvato, dopo "riprendi" (verify è già passato)
        self.say(f"Executing task in {self.backend.label}.")
        if self.monitor is not None:
            self.monitor.start(self.backend)
        try:
            return self._run(msg, waypoints, clock)
        finally:
            if self.monitor is not None:
                self.monitor.stop()

    def _run(self, msg: Message, waypoints: list, clock) -> Message:
        done = []
        for wp in waypoints:
            ok, why = self.safety.step_ok(wp)
            if ok:
                tick = clock or self.safety.clock
                t0 = tick()
                res = self.backend.run_step(wp)
                if not res.get("ok"):
                    ok, why = False, res.get("error", "backend error")
                    self.safety.estop(f"backend error: {why}")
                else:
                    ok, why = self.safety.step_finished(wp, tick() - t0)
            if not ok:
                self.backend.stop()
                t = self.monitor.triggered if self.monitor is not None else None
                if t is not None:              # V9: fermato dalla persona mentre si muoveva
                    why = f"stopped during motion by {t['source']} at step {wp['name']}"
                return msg.reply("execution_result", {"executed": done, "stopped_at": wp["name"],
                                                      "stop": getattr(self.backend, "stop_info", None)},
                                 ok=False, error=why)
            done.append(wp["name"])
        out = {"ok": True, "executed": done, "backend": self.backend.name}
        if hasattr(self.backend, "drink_summary"):
            out["drink"] = self.backend.drink_summary()       # V8.1: quanta acqua è arrivata davvero
        return msg.reply("execution_result", out)

    def on_stop(self, msg: Message) -> Message:
        self.backend.stop()          # lo stop è sempre permesso, da chiunque
        return msg.reply("stopped", {"backend": self.backend.name})
