"""Channel-neutral approval handling.

Turns an inbound message ("YES 3", "no", "status") into an action and a reply.
Shared by every channel so SMS and Telegram enforce identical rules: only an
authorized sender, only open incidents, and only the exact command already
stored on the incident. A reply can never introduce a new command to run.
"""
from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from typing import Callable, Optional

from jarvis.storage import Storage
from jarvis.tools.incidents import execute_incident_fix

logger = logging.getLogger("jarvis.approvals")

APPROVE_WORDS = {"yes", "y", "ok", "okay", "approve", "go", "run", "fix", "do"}
DISMISS_WORDS = {"no", "n", "dismiss", "ignore", "skip", "cancel"}

HELP_TEXT = (
    'Reply "YES <id>" to run a proposed fix, "NO <id>" to dismiss it, '
    'or "STATUS" to list open incidents.'
)

MAX_RESULT_CHARS = 500


@dataclass
class ParsedReply:
    action: str  # "approve" | "dismiss" | "status" | "unknown"
    incident_id: Optional[int] = None


def parse_reply(body: str) -> ParsedReply:
    text = (body or "").strip().lower()
    if not text:
        return ParsedReply(action="unknown")
    if text == "status":
        return ParsedReply(action="status")

    tokens = text.split()
    incident_id = None
    for token in tokens:
        match = re.fullmatch(r"#?(\d+)", token)
        if match:
            incident_id = int(match.group(1))
            break

    first = tokens[0]
    if first in APPROVE_WORDS:
        return ParsedReply(action="approve", incident_id=incident_id)
    if first in DISMISS_WORDS:
        return ParsedReply(action="dismiss", incident_id=incident_id)
    return ParsedReply(action="unknown")


class ApprovalHandler:
    """Maps an inbound message to an action and a reply string."""

    def __init__(
        self,
        storage: Storage,
        channel,
        spawn: Callable[[Callable[[], None]], None] | None = None,
    ):
        self.storage = storage
        self.channel = channel
        # Fixes run off-thread so a webhook can answer within its timeout and a
        # poll loop keeps polling; tests inject a synchronous spawn.
        self._spawn = spawn or (lambda fn: threading.Thread(target=fn, daemon=True).start())

    def handle(self, sender: str, body: str) -> Optional[str]:
        """Returns reply text, or None for senders we don't respond to at all."""
        if not self.channel.is_authorized(sender):
            logger.warning("Ignoring message from unauthorized sender.")
            return None

        parsed = parse_reply(body)
        if parsed.action == "status":
            return self._status()
        if parsed.action == "approve":
            return self._approve(parsed.incident_id)
        if parsed.action == "dismiss":
            return self._dismiss(parsed.incident_id)
        return HELP_TEXT

    def _status(self) -> str:
        incidents = self.storage.list_incidents(status="open")
        if not incidents:
            return "No open incidents. All quiet."
        lines = []
        for inc in incidents:
            fix = f" Fix: {inc.proposed_fix}" if inc.proposed_fix else " (no fix proposed)"
            lines.append(f"#{inc.id}: {inc.description}{fix}")
        return "\n".join(lines)

    def _resolve_target(self, incident_id: Optional[int]):
        open_incidents = self.storage.list_incidents(status="open")
        if incident_id is not None:
            for inc in open_incidents:
                if inc.id == incident_id:
                    return inc, None
            return None, f"Incident #{incident_id} isn't open. {HELP_TEXT}"
        if len(open_incidents) == 1:
            return open_incidents[0], None
        if not open_incidents:
            return None, "No open incidents. All quiet."
        return None, "Multiple incidents are open -- reply with the number, e.g. YES 3.\n" + self._status()

    def _approve(self, incident_id: Optional[int]) -> str:
        incident, error = self._resolve_target(incident_id)
        if error:
            return error
        if not incident.proposed_fix:
            return f"Incident #{incident.id} has no proposed fix to run. {HELP_TEXT}"

        target_id = incident.id

        def run() -> None:
            try:
                output = execute_incident_fix(self.storage, target_id)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Fix for incident #%s failed", target_id)
                output = f"Fix failed: {exc}"
            summary = output.strip()[:MAX_RESULT_CHARS] or "(no output)"
            try:
                self.channel.send(f"Incident #{target_id} fix finished:\n{summary}")
            except Exception:  # noqa: BLE001
                logger.exception("Could not report the result for incident #%s", target_id)

        self._spawn(run)
        return f"On it -- running the fix for incident #{target_id}. I'll send you the result."

    def _dismiss(self, incident_id: Optional[int]) -> str:
        incident, error = self._resolve_target(incident_id)
        if error:
            return error
        self.storage.resolve_incident(incident.id, status="dismissed")
        return f"Incident #{incident.id} dismissed. I won't touch it."
