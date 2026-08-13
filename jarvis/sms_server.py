"""Inbound SMS webhook: approve or dismiss incident fixes by texting back.

Twilio POSTs here when the user replies to a Jarvis alert. Because a text
reply can trigger shell-command execution, this endpoint is deliberately
paranoid:

- Requests must carry a valid X-Twilio-Signature for the configured public
  webhook URL. No public URL configured -> every request is rejected (fail
  closed). SMS_ALLOW_UNSIGNED=true skips this for local development only.
- Only messages from USER_PHONE_NUMBER are acted on; anything else gets no
  reply at all (no information leak to strangers).
- Approval runs only the exact command stored on an *open* incident --
  the reply can never introduce a new command to execute.
"""
from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from typing import Callable, Optional

from jarvis.config import Config
from jarvis.storage import Storage
from jarvis.tools.incidents import execute_incident_fix
from jarvis.tools.notify import Notifier

logger = logging.getLogger("jarvis.sms")

APPROVE_WORDS = {"yes", "y", "ok", "okay", "approve", "go", "run", "fix", "do"}
DISMISS_WORDS = {"no", "n", "dismiss", "ignore", "skip", "cancel"}

HELP_TEXT = (
    'Reply "YES <id>" to run a proposed fix, "NO <id>" to dismiss it, '
    'or "STATUS" to list open incidents.'
)

# Twilio SMS bodies cap out well above this; keep result texts readable.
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


def _normalize_number(number: str | None) -> str:
    return re.sub(r"[^\d+]", "", number or "")


class SmsCommandHandler:
    """Turns an inbound SMS into an action + reply text. No web framework here."""

    def __init__(
        self,
        config: Config,
        storage: Storage,
        notifier: Notifier,
        spawn: Callable[[Callable[[], None]], None] | None = None,
    ):
        self.config = config
        self.storage = storage
        self.notifier = notifier
        # Fix execution happens off-thread so the webhook can answer Twilio
        # within its timeout; tests inject a synchronous spawn.
        self._spawn = spawn or (lambda fn: threading.Thread(target=fn, daemon=True).start())

    def handle(self, from_number: str, body: str) -> Optional[str]:
        """Returns the reply text, or None for senders we don't talk to."""
        if _normalize_number(from_number) != _normalize_number(self.config.user_phone_number):
            logger.warning("Ignoring SMS from unrecognized number.")
            return None

        parsed = parse_reply(body)
        if parsed.action == "status":
            return self._status()
        if parsed.action == "approve":
            return self._approve(parsed.incident_id)
        if parsed.action == "dismiss":
            return self._dismiss(parsed.incident_id)
        return HELP_TEXT

    # -- actions -----------------------------------------------------------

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
        """Find which incident a reply refers to, or explain why we can't."""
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
                self.notifier.send_sms(f"Incident #{target_id} fix finished:\n{summary}")
            except Exception:  # noqa: BLE001
                logger.exception("Could not text the result for incident #%s", target_id)

        self._spawn(run)
        return f"On it -- running the fix for incident #{target_id}. I'll text you the result."

    def _dismiss(self, incident_id: Optional[int]) -> str:
        incident, error = self._resolve_target(incident_id)
        if error:
            return error
        self.storage.resolve_incident(incident.id, status="dismissed")
        return f"Incident #{incident.id} dismissed. I won't touch it."


def create_app(config: Config, storage: Storage, notifier: Notifier):
    """Build the Flask app. Imports are local so the module stays importable
    (for parse/handler tests) without Flask installed."""
    from flask import Flask, request
    from twilio.request_validator import RequestValidator
    from twilio.twiml.messaging_response import MessagingResponse

    app = Flask("jarvis-sms")
    handler = SmsCommandHandler(config, storage, notifier)
    validator = RequestValidator(config.twilio_auth_token or "")

    if config.sms_allow_unsigned:
        logger.warning(
            "SMS_ALLOW_UNSIGNED is enabled: webhook signature validation is OFF. "
            "Never run this way outside local development."
        )

    def request_is_authentic() -> bool:
        if config.sms_allow_unsigned:
            return True
        if not config.sms_webhook_public_url or not config.twilio_auth_token:
            logger.error(
                "Rejecting webhook request: SMS_WEBHOOK_PUBLIC_URL/TWILIO_AUTH_TOKEN "
                "not configured, failing closed."
            )
            return False
        signature = request.headers.get("X-Twilio-Signature", "")
        return validator.validate(config.sms_webhook_public_url, request.form, signature)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/sms")
    def sms():
        if not request_is_authentic():
            return "Forbidden", 403
        reply = handler.handle(request.form.get("From", ""), request.form.get("Body", ""))
        response = MessagingResponse()
        if reply:
            response.message(reply)
        return str(response), 200, {"Content-Type": "application/xml"}

    return app


def run_sms_server(config: Config, storage: Storage, notifier: Notifier) -> None:
    from waitress import serve

    app = create_app(config, storage, notifier)
    logger.info("SMS webhook listening on %s:%s", config.sms_webhook_host, config.sms_webhook_port)
    serve(app, host=config.sms_webhook_host, port=config.sms_webhook_port)
