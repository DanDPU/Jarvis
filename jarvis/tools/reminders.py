"""Reminder/task management tool backed by Storage."""
from __future__ import annotations

import time
from typing import Any

from jarvis.storage import Storage

TOOL_SCHEMAS = [
    {
        "name": "add_reminder",
        "description": "Add a reminder or task for the user to be tracked. Optionally give it a due time.",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "What to remind the user about."},
                "due_in_minutes": {
                    "type": "number",
                    "description": "Optional: minutes from now when this is due.",
                },
            },
            "required": ["text"],
        },
    },
    {
        "name": "list_reminders",
        "description": "List the user's open (not yet completed) reminders/tasks.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "complete_reminder",
        "description": "Mark a reminder as done, given its id.",
        "input_schema": {
            "type": "object",
            "properties": {"reminder_id": {"type": "integer"}},
            "required": ["reminder_id"],
        },
    },
]


class RemindersTool:
    def __init__(self, storage: Storage):
        self.storage = storage

    def dispatch(self, name: str, tool_input: dict[str, Any]) -> str:
        if name == "add_reminder":
            due_at = None
            if tool_input.get("due_in_minutes") is not None:
                due_at = time.time() + float(tool_input["due_in_minutes"]) * 60
            reminder = self.storage.add_reminder(tool_input["text"], due_at)
            return f"Reminder #{reminder.id} added: {reminder.text}"

        if name == "list_reminders":
            reminders = self.storage.list_reminders()
            if not reminders:
                return "No open reminders."
            lines = [f"#{r.id}: {r.text}" for r in reminders]
            return "\n".join(lines)

        if name == "complete_reminder":
            ok = self.storage.complete_reminder(int(tool_input["reminder_id"]))
            return "Done." if ok else "No reminder with that id."

        raise ValueError(f"Unknown reminders tool: {name}")
