"""Bus dei messaggi in memoria (V1).

Tutti gli agenti si registrano qui. Ogni messaggio viene salvato in un file
JSONL (logs/), così possiamo rileggere cosa è successo.
Nella V6 il bus locale verrà sostituito (o affiancato) da A2A.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from protocols.messages import Message

if TYPE_CHECKING:
    from agents.base import BaseAgent


class MessageBus:
    def __init__(self, log_path: Path | None = None):
        self.agents: dict[str, "BaseAgent"] = {}
        self.history: list[Message] = []
        self.log_path = log_path
        if log_path:
            log_path.parent.mkdir(parents=True, exist_ok=True)

    def register(self, agent: "BaseAgent") -> None:
        self.agents[agent.name] = agent
        agent.bus = self

    def send(self, msg: Message) -> Message:
        """Invia un messaggio e restituisce la risposta dell'agente destinatario."""
        self._record(msg)
        if msg.receiver not in self.agents:
            answer = msg.reply("error", ok=False, error=f"agente '{msg.receiver}' non registrato")
        else:
            try:
                answer = self.agents[msg.receiver].handle(msg)
            except Exception as exc:  # un agente non deve far crollare tutto
                answer = msg.reply("error", ok=False, error=f"{type(exc).__name__}: {exc}")
        self._record(answer)
        return answer

    def _record(self, msg: Message) -> None:
        self.history.append(msg)
        if self.log_path:
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(msg.to_json() + "\n")
