"""Long-polling listener for Telegram approvals.

Runs as a background thread inside `jarvis daemon`. Because it polls outward,
no inbound network path to the server is needed.
"""
from __future__ import annotations

import logging
import threading

from jarvis.approvals import ApprovalHandler
from jarvis.channels.telegram_channel import TelegramChannel, extract_message
from jarvis.storage import Storage

logger = logging.getLogger("jarvis.telegram")

# Back off this long after a network error so a flaky connection doesn't spin.
ERROR_BACKOFF_SECONDS = 15


class TelegramListener:
    def __init__(self, storage: Storage, channel: TelegramChannel, handler: ApprovalHandler | None = None):
        self.storage = storage
        self.channel = channel
        self.handler = handler or ApprovalHandler(storage, channel)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._offset: int | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self.run_forever, daemon=True)
        self._thread.start()
        logger.info("Telegram listener started (long polling).")

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)

    def run_forever(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.poll_once()
            except Exception:  # noqa: BLE001
                logger.exception("Telegram poll failed; backing off")
                self._stop_event.wait(ERROR_BACKOFF_SECONDS)

    def poll_once(self) -> int:
        """One long-poll cycle. Returns how many updates were processed."""
        updates = self.channel.fetch_updates(self._offset)
        for update in updates:
            # Advance past this update even if we ignore it, or it replays forever.
            self._offset = update["update_id"] + 1
            message = extract_message(update)
            if message is None:
                continue
            sender, text = message
            reply = self.handler.handle(sender, text)
            if reply is None:
                continue  # unauthorized sender: stay silent
            try:
                self.channel.send(reply)
            except Exception:  # noqa: BLE001
                logger.exception("Failed to send Telegram reply")
        return len(updates)
