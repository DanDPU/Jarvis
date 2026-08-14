"""Notification channel interface.

A channel is how Jarvis reaches the user and how the user answers back. The
rest of the system talks to this interface only, so swapping Twilio for
Telegram (or running something else entirely) doesn't touch the monitor,
the agent, or the approval logic.
"""
from __future__ import annotations

import logging
from typing import Protocol, runtime_checkable

logger = logging.getLogger("jarvis.channels")


@runtime_checkable
class NotificationChannel(Protocol):
    name: str
    # True only for channels that ring an actual phone. Used to route urgent
    # alerts to something that can wake someone up.
    supports_voice: bool

    def send(self, text: str) -> str:
        """Deliver a message to the user."""
        ...

    def call(self, text: str) -> str:
        """Reach the user more insistently (a real phone call where the channel
        supports one). Channels without voice should escalate however they can
        and say so, rather than failing."""
        ...

    def is_authorized(self, sender: str) -> bool:
        """Whether an inbound message from `sender` may act on incidents."""
        ...


class LoggingChannel:
    """Fallback when no channel is configured: log instead of failing.

    Keeps the monitor, reminders, and tests fully functional on a machine with
    no Telegram bot or Twilio account attached.
    """

    name = "log"
    supports_voice = False

    def send(self, text: str) -> str:
        logger.info("[no channel configured] would send: %s", text)
        return "No notification channel configured; logged the message instead."

    def call(self, text: str) -> str:
        logger.info("[no channel configured] would call and say: %s", text)
        return "No notification channel configured; logged the message instead."

    def is_authorized(self, sender: str) -> bool:  # noqa: ARG002
        return False
