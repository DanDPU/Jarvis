"""Autonomous background health monitor.

Periodically checks system health. When it finds a problem, it asks the
Jarvis agent to diagnose it and propose a fix, records an incident, and
notifies the user (SMS, or a call for urgent issues). It never runs the fix
itself -- the user reviews and approves it later via the agent's
`approve_incident_fix` tool (e.g. by saying "Ok Jarvis, go ahead").
"""
from __future__ import annotations

import logging
import threading
import time

from jarvis.agent import JarvisAgent
from jarvis.config import Config
from jarvis.storage import Storage
from jarvis.tools.system import get_system_health

logger = logging.getLogger("jarvis.monitor")


class HealthMonitor:
    def __init__(self, config: Config, storage: Storage, agent: JarvisAgent):
        self.config = config
        self.storage = storage
        self.agent = agent
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        logger.info("Health monitor started (interval=%ss)", self.config.monitor_interval_seconds)

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.check_once()
            except Exception:  # noqa: BLE001
                logger.exception("Health check failed")
            self._stop_event.wait(self.config.monitor_interval_seconds)

    def check_once(self) -> None:
        health = get_system_health(self.config.monitor_services)
        problems = self._find_problems(health)
        if not problems:
            return

        open_descriptions = {i.description for i in self.storage.list_incidents(status="open")}
        for problem in problems:
            if problem in open_descriptions:
                continue  # already being tracked, don't spam the user again
            self._handle_problem(problem, health)

    def _find_problems(self, health: dict) -> list[str]:
        problems = []

        disk = health.get("disk") or {}
        if disk.get("used_pct", 0) >= self.config.monitor_disk_threshold_pct:
            problems.append(f"Disk usage is at {disk['used_pct']}%, above the configured threshold.")

        for service, status in (health.get("services") or {}).items():
            if status != "active":
                problems.append(f"Service '{service}' is not active (status: {status}).")

        return problems

    def _handle_problem(self, problem: str, health: dict) -> None:
        logger.warning("Health issue detected: %s", problem)

        diagnosis_prompt = (
            "Autonomous monitoring just detected an issue on the server. "
            f"Issue: {problem}\n\n"
            f"Current health snapshot: {health}\n\n"
            "Diagnose the likely cause, and propose a single, minimal, safe shell command "
            "that would address it (use run_shell_command with confirmed=false to show the "
            "plan). Then call notify_user with a short, clear summary of the issue and the "
            "fix you propose, making clear you're waiting for approval. Set urgent=true if "
            "this looks serious."
        )
        reply = self.agent.send(diagnosis_prompt)

        proposed_fix = self._last_proposed_command()
        self.storage.create_incident(description=problem, diagnosis=reply, proposed_fix=proposed_fix)

    def _last_proposed_command(self) -> str | None:
        for message in reversed(self.agent.messages):
            if message["role"] != "assistant":
                continue
            for block in message["content"]:
                block_type = getattr(block, "type", None) or (block.get("type") if isinstance(block, dict) else None)
                if block_type == "tool_use":
                    name = getattr(block, "name", None) or block.get("name")
                    if name == "run_shell_command":
                        tool_input = getattr(block, "input", None) or block.get("input")
                        return tool_input.get("command")
        return None
