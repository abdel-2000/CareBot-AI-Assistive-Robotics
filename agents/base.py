"""Classe base per tutti gli agenti."""
from __future__ import annotations

from typing import Callable

from protocols.messages import Message


class BaseAgent:
    name = "base"
    title = "Base Agent"

    def __init__(self, say: Callable[[str, str], None] | None = None):
        self.bus = None
        self._say = say or (lambda who, text: print(f"{who}:\n    {text}\n"))

    def say(self, text: str) -> None:
        """Stampa una riga leggibile nella sequenza (come nel README)."""
        self._say(self.title, text)

    def handle(self, msg: Message) -> Message:
        method = getattr(self, f"on_{msg.intent}", None)
        if method is None:
            return msg.reply("error", ok=False, error=f"{self.name}: intent '{msg.intent}' non supportato")
        return method(msg)
