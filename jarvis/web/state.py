"""Shared state assembly for the dashboard: cached health and metric history.

Health checks shell out to systemctl, so they're cached rather than run per
request -- with a live event stream open, an uncached check would fire every
couple of seconds per connected browser.
"""
from __future__ import annotations

import threading
import time
from collections import deque

from jarvis.config import Config
from jarvis.storage import Storage
from jarvis.tools.system import get_system_health

HEALTH_CACHE_SECONDS = 3.0
HISTORY_SAMPLES = 120  # at 10s apart, ~20 minutes of trend


class HealthCache:
    """Health snapshot shared by every request and stream."""

    def __init__(self, config: Config, ttl: float = HEALTH_CACHE_SECONDS):
        self.config = config
        self.ttl = ttl
        self._lock = threading.Lock()
        self._value: dict | None = None
        self._fetched_at = 0.0

    def get(self) -> dict:
        with self._lock:
            fresh = self._value is not None and (time.time() - self._fetched_at) < self.ttl
            if fresh:
                return self._value
        # Run the check outside the lock so a slow systemctl doesn't block readers.
        health = get_system_health(self.config.monitor_services)
        with self._lock:
            self._value = health
            self._fetched_at = time.time()
        return health


class MetricHistory:
    """Rolling disk/memory samples, for the trend sparklines."""

    def __init__(self, maxlen: int = HISTORY_SAMPLES):
        self._samples: deque = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def record(self, health: dict) -> None:
        disk = (health.get("disk") or {}).get("used_pct")
        memory = (health.get("memory") or {}).get("used_pct")
        with self._lock:
            self._samples.append({"t": time.time(), "disk": disk, "memory": memory})

    def series(self) -> list[dict]:
        with self._lock:
            return list(self._samples)


def build_state(config: Config, storage: Storage, health_cache: HealthCache, history: MetricHistory) -> dict:
    health = health_cache.get()
    incidents = [
        {
            "id": i.id,
            "description": i.description,
            "diagnosis": i.diagnosis,
            "proposed_fix": i.proposed_fix,
            "created_at": i.created_at,
            "problem_key": i.problem_key,
        }
        for i in storage.list_incidents(status="open")
    ]
    reminders = [
        {"id": r.id, "text": r.text, "due_at": r.due_at, "notified": r.notified}
        for r in storage.list_reminders()
    ]
    activity = [
        {
            "id": i.id,
            "description": i.description,
            "status": i.status,
            "created_at": i.created_at,
            "resolved_at": i.resolved_at,
            "problem_key": i.problem_key,
        }
        for i in storage.list_incidents()[:25]
    ]
    return {
        "health": health,
        "incidents": incidents,
        "reminders": reminders,
        "activity": activity,
        "history": history.series(),
        "thresholds": {
            "disk": config.monitor_disk_threshold_pct,
            "memory": config.monitor_memory_threshold_pct,
        },
        "watching": {
            "services": config.monitor_services,
            "urls": config.monitor_http_urls,
            "logs": config.monitor_log_files,
        },
    }
