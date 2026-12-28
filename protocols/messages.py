"""Messaggi tra agenti (V1).

Formato semplice e indipendente: nella V6 lo mapperemo sul protocollo A2A
(sender/receiver -> agent card, intent -> skill, payload -> message parts).
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Message:
    sender: str
    receiver: str
    intent: str
    payload: dict[str, Any] = field(default_factory=dict)
    task_id: str = ""
    ok: bool = True
    error: str = ""
    msg_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    timestamp: float = field(default_factory=time.time)

    def reply(self, intent: str, payload: dict[str, Any] | None = None,
              ok: bool = True, error: str = "") -> "Message":
        """Risposta al mittente, con lo stesso task_id."""
        return Message(sender=self.receiver, receiver=self.sender, intent=intent,
                       payload=payload or {}, task_id=self.task_id, ok=ok, error=error)

    def to_json(self) -> str:
        # V11.4.3: il LOG non deve mai far fallire un comando (es. array numpy nello stop): li converte
        return json.dumps(asdict(self), ensure_ascii=False, default=_plain)


def _plain(o):
    """numpy (array, float32, int64...) -> tipi normali; il resto -> testo."""
    if hasattr(o, "tolist"):
        return o.tolist()
    if hasattr(o, "item"):
        return o.item()
    return str(o)
