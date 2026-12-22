"""Digital Twin Agent (V1: stato del robot in memoria).

V9: sincronizza lo stato con il digital twin su Cyberwave.
"""
from __future__ import annotations

import copy

from agents.base import BaseAgent
from protocols.messages import Message


class DigitalTwinAgent(BaseAgent):
    name = "digital_twin"
    title = "Digital Twin Agent"

    def __init__(self, **kw):
        super().__init__(**kw)
        self.state = {"pose": "home", "gripper": "open", "holding": None, "tasks_done": 0}

    def on_update_state(self, msg: Message) -> Message:
        self.say("Updating robot state.")
        self.state.update(msg.payload.get("state", {}))
        return msg.reply("state", {"state": copy.deepcopy(self.state)})

    def on_get_state(self, msg: Message) -> Message:
        return msg.reply("state", {"state": copy.deepcopy(self.state)})
