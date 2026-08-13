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
    """Runs health checks on a background thread.

    The monitor owns a JarvisAgent separate from any interactive (chat/voice)
    agent: they run on different threads, and diagnosis turns shouldn't leak
    into -- or race with -- the conversation the user is having.
    """

    def __init__(
        self,
        config: Config,
        storage: Storage,
        agent: JarvisAgent | None = None,
    ):
        self.config = config
        self.storage = storage
        self.agent = agent if agent is not None else JarvisAgent(config, storage)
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
        self._check_due_reminders()

        health = get_system_health(self.config.monitor_services)
        problems = self._find_problems(health)
        if not problems:
            return

        open_descriptions = {i.description for i in self.storage.list_incidents(status="open")}
        for problem, urgent in problems:
            if problem in open_descriptions:
                continue  # already being tracked, don't spam the user again
            self._handle_problem(problem, health, urgent=urgent)

    def _check_due_reminders(self) -> None:
        for reminder in self.storage.list_due_reminders():
            logger.info("Reminder #%s is due: %s", reminder.id, reminder.text)
            try:
                self.agent.notifier.send_sms(f"Reminder: {reminder.text}")
            except Exception:  # noqa: BLE001
                logger.exception("Failed to send reminder #%s", reminder.id)
                continue
            # Only mark as alerted once the notification actually went out, so a
            # transient send failure retries on the next pass instead of going silent.
            self.storage.mark_reminder_notified(reminder.id)

    def _find_problems(self, health: dict) -> list[tuple[str, bool]]:
        """Returns (description, urgent) pairs. A down service is urgent
        (call + text); a filling disk gets a text."""
        problems: list[tuple[str, bool]] = []

        disk = health.get("disk") or {}
        if disk.get("used_pct", 0) >= self.config.monitor_disk_threshold_pct:
            problems.append(
                (f"Disk usage is at {disk['used_pct']}%, above the configured threshold.", False)
            )

        for service, status in (health.get("services") or {}).items():
            if status != "active":
                problems.append((f"Service '{service}' is not active (status: {status}).", True))

        return problems

    def _handle_problem(self, problem: str, health: dict, urgent: bool = False) -> None:
        logger.warning("Health issue detected: %s", problem)

        # Each diagnosis is a standalone conversation. Otherwise the fix proposed for
        # an earlier incident stays in history, and _last_proposed_command can attach
        # that stale command to this incident -- which the user could then approve.
        self.agent.reset()

        diagnosis_prompt = (
            "Autonomous monitoring just detected an issue on the server. "
            f"Issue: {problem}\n\n"
            f"Current health snapshot: {health}\n\n"
            "Diagnose the likely cause and propose a single, minimal, safe shell command "
            "that would address it (use run_shell_command with confirmed=false to show the "
            "plan -- never confirmed=true). Do NOT send any notifications yourself; the "
            "monitoring system alerts the user and handles their approval."
        )
        reply = self.agent.send(diagnosis_prompt)

        proposed_fix = self._last_proposed_command()
        incident = self.storage.create_incident(
            description=problem, diagnosis=reply, proposed_fix=proposed_fix
        )
        self._notify_incident(incident.id, problem, proposed_fix, urgent)

    def _notify_incident(
        self, incident_id: int, problem: str, proposed_fix: str | None, urgent: bool
    ) -> None:
        """Deterministic alert: sent by the monitor itself, not left to the LLM,
        so the user always gets the incident id they need to reply with."""
        if proposed_fix:
            sms = (
                f"Jarvis: {problem} (incident #{incident_id})\n"
                f"Proposed fix: {proposed_fix}\n"
                f"Reply YES {incident_id} to run it, NO {incident_id} to dismiss, "
                f"STATUS for all open incidents."
            )
        else:
            sms = (
                f"Jarvis: {problem} (incident #{incident_id})\n"
                "I couldn't determine a safe automatic fix; this one needs your eyes. "
                "Reply STATUS to review open incidents."
            )
        try:
            self.agent.notifier.send_sms(sms)
            if urgent:
                self.agent.notifier.make_call(
                    f"This is Jarvis. {problem} I've texted you the details"
                    + (
                        f" and a proposed fix. Reply yes {incident_id} to approve it."
                        if proposed_fix
                        else "."
                    )
                )
        except Exception:  # noqa: BLE001
            logger.exception("Failed to notify the user about incident #%s", incident_id)

    def _last_proposed_command(self) -> str | None:
        for message in reversed(self.agent.messages):
            if message.role != "assistant":
                continue
            for tc in message.tool_calls:
                if tc.name == "run_shell_command":
                    return tc.input.get("command")
        return None
