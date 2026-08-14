"""Pluggable notification channels."""
from __future__ import annotations

import logging

from jarvis.channels.base import LoggingChannel, NotificationChannel
from jarvis.channels.composite import CompositeChannel
from jarvis.channels.telegram_channel import TelegramChannel
from jarvis.channels.twilio_channel import TwilioChannel

logger = logging.getLogger("jarvis.channels")

__all__ = [
    "CompositeChannel",
    "LoggingChannel",
    "NotificationChannel",
    "TelegramChannel",
    "TwilioChannel",
    "build_channel",
    "iter_channels",
]


VALID_CHANNELS = ("telegram", "twilio")


def build_channel(config) -> NotificationChannel:
    """Pick a channel from config.

    Accepts a single name, "none", "auto", or a "+"-joined combination such as
    "telegram+twilio" -- the first is used for messages, and urgent alerts are
    routed to whichever member can ring a phone.

    "auto" (the default) uses whichever is actually configured, preferring
    Telegram since it needs no public endpoint. Falls back to logging so a
    machine with no channel set up still runs.
    """
    choice = (config.notify_channel or "auto").lower().strip()

    def telegram():
        return TelegramChannel(config.telegram_bot_token, config.telegram_chat_id)

    def twilio():
        return TwilioChannel(
            config.twilio_account_sid,
            config.twilio_auth_token,
            config.twilio_from_number,
            config.user_phone_number,
        )

    builders = {"telegram": telegram, "twilio": twilio}

    if choice == "none":
        return LoggingChannel()

    if choice == "auto":
        available = [b() for b in (telegram, twilio)]
        configured = [c for c in available if c.configured]
        if not configured:
            logger.info("No notification channel configured; alerts will be logged only.")
            return LoggingChannel()
        # Both set up: message over Telegram (free), ring the phone when urgent.
        return configured[0] if len(configured) == 1 else CompositeChannel(configured)

    names = [part.strip() for part in choice.split("+") if part.strip()]
    unknown = [n for n in names if n not in builders]
    if unknown or not names:
        raise RuntimeError(
            f"Invalid NOTIFY_CHANNEL '{choice}'; expected {', '.join(VALID_CHANNELS)}, "
            'none, auto, or a combination like "telegram+twilio".'
        )

    # Explicit choices are honored even when unconfigured, so a typo in the
    # credentials surfaces as that channel logging instead of silently vanishing.
    selected = [builders[name]() for name in dict.fromkeys(names)]
    return selected[0] if len(selected) == 1 else CompositeChannel(selected)


def iter_channels(channel) -> list:
    """Flatten a channel into its constituents, so callers (the daemon) can start
    an inbound listener for each one."""
    members = getattr(channel, "members", None)
    return members() if callable(members) else [channel]
