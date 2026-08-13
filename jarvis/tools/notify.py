"""Outbound call/SMS notifications via Twilio.

If Twilio isn't configured, calls/texts are logged locally instead of
failing, so the rest of Jarvis keeps working without a Twilio account.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("jarvis.notify")

TOOL_SCHEMAS = [
    {
        "name": "notify_user",
        "description": (
            "Reach out to the user outside of the current conversation, e.g. when an "
            "autonomous monitoring check finds an issue. Sends a text message, and can "
            "also place a phone call for urgent issues."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "What to tell the user."},
                "urgent": {
                    "type": "boolean",
                    "description": "If true, also place a phone call in addition to texting.",
                },
            },
            "required": ["message"],
        },
    },
]


class Notifier:
    def __init__(
        self,
        account_sid: str | None,
        auth_token: str | None,
        from_number: str | None,
        to_number: str | None,
    ):
        self.account_sid = account_sid
        self.auth_token = auth_token
        self.from_number = from_number
        self.to_number = to_number

    @property
    def configured(self) -> bool:
        return bool(self.account_sid and self.auth_token and self.from_number and self.to_number)

    def _client(self):
        from twilio.rest import Client

        return Client(self.account_sid, self.auth_token)

    def send_sms(self, body: str) -> str:
        if not self.configured:
            logger.info("[SMS not configured] Would text: %s", body)
            return "Twilio is not configured; logged message instead of sending SMS."
        client = self._client()
        client.messages.create(body=body, from_=self.from_number, to=self.to_number)
        return "SMS sent."

    def make_call(self, message: str) -> str:
        if not self.configured:
            logger.info("[Call not configured] Would call and say: %s", message)
            return "Twilio is not configured; logged message instead of placing a call."
        client = self._client()
        twiml = f"<Response><Say>{_escape_twiml(message)}</Say></Response>"
        client.calls.create(twiml=twiml, from_=self.from_number, to=self.to_number)
        return "Call placed."

    def dispatch(self, name: str, tool_input: dict[str, Any]) -> str:
        if name != "notify_user":
            raise ValueError(f"Unknown notify tool: {name}")

        message = tool_input["message"]
        results = [self.send_sms(message)]
        if tool_input.get("urgent"):
            results.append(self.make_call(message))
        return " ".join(results)


def _escape_twiml(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
