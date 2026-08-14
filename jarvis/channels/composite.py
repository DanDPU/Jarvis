"""Combine channels: routine messages one way, urgent calls another.

The motivating setup is `NOTIFY_CHANNEL=telegram+twilio` -- everyday alerts
arrive free over Telegram, but an outage rings an actual phone, because a
Telegram notification doesn't reliably wake anyone at 3am.

Routing:
- send()  -> the primary (first) channel.
- call()  -> the first channel that can really ring a phone; if none can, the
             primary's own escalation.
- is_authorized() -> any member. You can reply from whichever one reached you.

The monitor already sends the written alert before escalating, so call() only
does the voice part and never duplicates the message.
"""
from __future__ import annotations

import logging

logger = logging.getLogger("jarvis.channels.composite")


class CompositeChannel:
    name = "composite"

    def __init__(self, channels: list):
        if not channels:
            raise ValueError("CompositeChannel needs at least one channel")
        self.channels = channels

    @property
    def primary(self):
        return self.channels[0]

    @property
    def supports_voice(self) -> bool:
        return any(c.supports_voice for c in self.channels)

    @property
    def voice_channel(self):
        return next((c for c in self.channels if c.supports_voice), None)

    def members(self) -> list:
        return list(self.channels)

    def send(self, text: str) -> str:
        return self.primary.send(text)

    def call(self, text: str) -> str:
        voice = self.voice_channel
        if voice is not None:
            try:
                return voice.call(text)
            except Exception as exc:  # noqa: BLE001
                # A failed phone call must not lose the alert entirely.
                logger.warning("Voice call via %s failed (%s); escalating on %s instead.",
                               voice.name, exc, self.primary.name)
        return self.primary.call(text)

    def is_authorized(self, sender: str) -> bool:
        return any(c.is_authorized(sender) for c in self.channels)
