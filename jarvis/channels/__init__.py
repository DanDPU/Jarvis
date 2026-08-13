"""Pluggable notification channels."""
from __future__ import annotations

import logging

from jarvis.channels.base import LoggingChannel, NotificationChannel
from jarvis.channels.telegram_channel import TelegramChannel
from jarvis.channels.twilio_channel import TwilioChannel

logger = logging.getLogger("jarvis.channels")

__all__ = [
    "LoggingChannel",
    "NotificationChannel",
    "TelegramChannel",
    "TwilioChannel",
    "build_channel",
]


def build_channel(config) -> NotificationChannel:
    """Pick a channel from config.

    "auto" (the default) uses whichever is actually configured, preferring
    Telegram since it needs no public endpoint. Falls back to logging so a
    machine with no channel set up still runs.
    """
    choice = (config.notify_channel or "auto").lower()

    telegram = TelegramChannel(config.telegram_bot_token, config.telegram_chat_id)
    twilio = TwilioChannel(
        config.twilio_account_sid,
        config.twilio_auth_token,
        config.twilio_from_number,
        config.user_phone_number,
    )

    if choice == "telegram":
        return telegram
    if choice == "twilio":
        return twilio
    if choice == "none":
        return LoggingChannel()
    if choice != "auto":
        raise RuntimeError(
            f"Invalid NOTIFY_CHANNEL '{choice}'; expected telegram, twilio, none, or auto."
        )

    if telegram.configured:
        return telegram
    if twilio.configured:
        return twilio
    logger.info("No notification channel configured; alerts will be logged only.")
    return LoggingChannel()
