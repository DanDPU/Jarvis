"""Telegram channel: free, two-way, and no public endpoint required.

Outbound uses the Bot API's sendMessage. Inbound uses long polling
(getUpdates), so Jarvis reaches out to Telegram rather than Telegram reaching
in -- no reverse proxy, no TLS certificate, no open firewall port. That makes
this the easiest channel to run on a home server.

Setup: talk to @BotFather to create a bot and get a token, then message your
new bot once and run `python -m jarvis.cli telegram-id` to discover the chat
id to authorize.
"""
from __future__ import annotations

import logging

import requests

logger = logging.getLogger("jarvis.channels.telegram")

API_BASE = "https://api.telegram.org"
# Telegram hard-limits a message to 4096 characters.
MAX_MESSAGE_CHARS = 4000


class TelegramChannel:
    name = "telegram"
    supports_voice = False

    def __init__(self, bot_token: str | None, chat_id: str | None, timeout: int = 15):
        self.bot_token = bot_token
        self.chat_id = str(chat_id) if chat_id else None
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    def _url(self, method: str) -> str:
        return f"{API_BASE}/bot{self.bot_token}/{method}"

    def send(self, text: str) -> str:
        if not self.configured:
            logger.info("[telegram not configured] would send: %s", text)
            return "Telegram is not configured; logged the message instead."
        body = text[:MAX_MESSAGE_CHARS]
        try:
            response = requests.post(
                self._url("sendMessage"),
                json={"chat_id": self.chat_id, "text": body},
                timeout=self.timeout,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            logger.error("Telegram send failed: %s", exc)
            raise
        return "Message sent."

    def call(self, text: str) -> str:
        """Telegram can't place a voice call. Escalate visibly instead of
        silently doing nothing, so urgent alerts still stand out."""
        return self.send(f"\U0001f6a8 URGENT \U0001f6a8\n{text}")

    def is_authorized(self, sender: str) -> bool:
        return bool(self.chat_id) and str(sender) == self.chat_id

    # -- inbound ---------------------------------------------------------

    def fetch_updates(self, offset: int | None, long_poll_seconds: int = 25) -> list[dict]:
        """Long-poll for new messages. Returns raw Telegram update objects."""
        params = {"timeout": long_poll_seconds}
        if offset is not None:
            params["offset"] = offset
        response = requests.get(
            self._url("getUpdates"),
            params=params,
            # Outlast the long poll, or every call times out client-side.
            timeout=long_poll_seconds + 10,
        )
        response.raise_for_status()
        payload = response.json()
        if not payload.get("ok"):
            raise RuntimeError(f"Telegram getUpdates failed: {payload}")
        return payload.get("result", [])


def extract_message(update: dict) -> tuple[str, str] | None:
    """Pull (chat_id, text) out of a Telegram update, or None if it isn't a
    plain text message (joins, edits, photos, and so on)."""
    message = update.get("message") or update.get("edited_message")
    if not message:
        return None
    text = message.get("text")
    chat_id = (message.get("chat") or {}).get("id")
    if text is None or chat_id is None:
        return None
    return str(chat_id), text
