"""Twilio channel: real SMS and real phone calls to a mobile number."""
from __future__ import annotations

import logging
import re

logger = logging.getLogger("jarvis.channels.twilio")


def normalize_number(number: str | None) -> str:
    return re.sub(r"[^\d+]", "", number or "")


def escape_twiml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class TwilioChannel:
    name = "twilio"
    supports_voice = True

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

    def send(self, text: str) -> str:
        if not self.configured:
            logger.info("[twilio not configured] would text: %s", text)
            return "Twilio is not configured; logged message instead of sending SMS."
        self._client().messages.create(body=text, from_=self.from_number, to=self.to_number)
        return "SMS sent."

    def call(self, text: str) -> str:
        if not self.configured:
            logger.info("[twilio not configured] would call and say: %s", text)
            return "Twilio is not configured; logged message instead of placing a call."
        twiml = f"<Response><Say>{escape_twiml(text)}</Say></Response>"
        self._client().calls.create(twiml=twiml, from_=self.from_number, to=self.to_number)
        return "Call placed."

    def is_authorized(self, sender: str) -> bool:
        return bool(self.to_number) and normalize_number(sender) == normalize_number(self.to_number)
