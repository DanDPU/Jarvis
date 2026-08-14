"""The notify_user tool: reach the user through the configured channel."""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("jarvis.notify")

TOOL_SCHEMAS = [
    {
        "name": "notify_user",
        "description": (
            "Reach out to the user outside of the current conversation, e.g. when an "
            "autonomous monitoring check finds an issue. Sends a message, and for urgent "
            "issues escalates (a phone call, where the channel supports one)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "What to tell the user."},
                "urgent": {
                    "type": "boolean",
                    "description": "If true, escalate beyond a normal message.",
                },
            },
            "required": ["message"],
        },
    },
]


class NotifyTool:
    def __init__(self, channel):
        self.channel = channel

    def dispatch(self, name: str, tool_input: dict[str, Any]) -> str:
        if name != "notify_user":
            raise ValueError(f"Unknown notify tool: {name}")

        message = tool_input["message"]
        if tool_input.get("urgent"):
            return self.channel.call(message)
        return self.channel.send(message)
