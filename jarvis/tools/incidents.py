"""Incident tools: lets the user, via conversation, see what the monitor flagged
and approve a proposed fix so it actually executes.
"""
from __future__ import annotations

from typing import Any

from jarvis.storage import Storage
from jarvis.tools.system import run_shell_command

TOOL_SCHEMAS = [
    {
        "name": "list_incidents",
        "description": "List open incidents found by autonomous monitoring, with their proposed fixes.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "approve_incident_fix",
        "description": (
            "Execute the proposed fix for an open incident, after the user has explicitly "
            "approved it in conversation (e.g. said 'go ahead' or 'do it')."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"incident_id": {"type": "integer"}},
            "required": ["incident_id"],
        },
    },
    {
        "name": "dismiss_incident",
        "description": "Close an incident without running its proposed fix (e.g. the user says to ignore it).",
        "input_schema": {
            "type": "object",
            "properties": {"incident_id": {"type": "integer"}},
            "required": ["incident_id"],
        },
    },
]


def execute_incident_fix(storage: Storage, incident_id: int) -> str:
    """Run an open incident's stored fix and mark it resolved.

    Shared by the chat/voice approval path (IncidentsTool) and the SMS
    reply-to-approve path, so both enforce identical rules: only open
    incidents, and only the exact stored command.
    """
    incident = storage.get_incident(incident_id)
    if incident.status != "open":
        return f"Incident #{incident.id} is not open (status: {incident.status})."
    if not incident.proposed_fix:
        return f"Incident #{incident.id} has no proposed fix to run."
    output = run_shell_command(incident.proposed_fix, confirmed=True)
    storage.resolve_incident(incident.id, status="resolved")
    return output


class IncidentsTool:
    def __init__(self, storage: Storage):
        self.storage = storage

    def dispatch(self, name: str, tool_input: dict[str, Any]) -> str:
        if name == "list_incidents":
            incidents = self.storage.list_incidents(status="open")
            if not incidents:
                return "No open incidents."
            lines = []
            for inc in incidents:
                lines.append(
                    f"#{inc.id}: {inc.description}\n"
                    f"  diagnosis: {inc.diagnosis}\n"
                    f"  proposed fix: {inc.proposed_fix}"
                )
            return "\n".join(lines)

        if name == "approve_incident_fix":
            incident_id = int(tool_input["incident_id"])
            output = execute_incident_fix(self.storage, incident_id)
            return f"Ran fix for incident #{incident_id}:\n{output}"

        if name == "dismiss_incident":
            ok = self.storage.resolve_incident(int(tool_input["incident_id"]), status="dismissed")
            return "Dismissed." if ok else "No incident with that id."

        raise ValueError(f"Unknown incidents tool: {name}")
