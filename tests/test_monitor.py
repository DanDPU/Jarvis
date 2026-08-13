import time

import pytest

from jarvis.config import Config
from jarvis.llm.base import LLMResponse, Msg, ToolCall
from jarvis.monitor import HealthMonitor
from jarvis.storage import Storage


class FakeAgent:
    """Minimal stand-in for JarvisAgent: records prompts, replays scripted tool calls."""

    def __init__(self, scripted_tool_calls=None):
        self.messages: list[Msg] = []
        self.prompts: list[str] = []
        self.resets = 0
        self._scripted = list(scripted_tool_calls or [])
        self.notifier = FakeNotifier()

    def reset(self):
        self.resets += 1
        self.messages = []

    def send(self, text: str) -> str:
        self.prompts.append(text)
        tool_calls = self._scripted.pop(0) if self._scripted else []
        self.messages.append(Msg(role="user", content=text))
        self.messages.append(Msg(role="assistant", content="diagnosis", tool_calls=tool_calls))
        return "diagnosis"


class FakeNotifier:
    def __init__(self, fail=False):
        self.sent: list[str] = []
        self.calls: list[str] = []
        self.fail = fail

    def send_sms(self, body: str) -> str:
        if self.fail:
            raise RuntimeError("twilio down")
        self.sent.append(body)
        return "SMS sent."

    def make_call(self, message: str) -> str:
        self.calls.append(message)
        return "Call placed."


@pytest.fixture
def config(tmp_path):
    return Config(
        anthropic_api_key="fake-key",
        db_path=str(tmp_path / "test.db"),
        monitor_disk_threshold_pct=0,  # force the disk check to always trip
    )


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "test.db"))


def test_monitor_records_incident_with_proposed_fix(config, storage):
    fix = [ToolCall(id="t1", name="run_shell_command", input={"command": "df -h", "confirmed": False})]
    agent = FakeAgent(scripted_tool_calls=[fix])
    monitor = HealthMonitor(config, storage, agent)

    monitor.check_once()

    incidents = storage.list_incidents(status="open")
    assert len(incidents) == 1
    assert incidents[0].proposed_fix == "df -h"


def test_monitor_does_not_reopen_the_same_problem(config, storage):
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)

    monitor.check_once()
    monitor.check_once()

    assert len(storage.list_incidents(status="open")) == 1


def test_stale_fix_does_not_leak_onto_a_later_incident(config, storage):
    """A diagnosis that proposes no command must not inherit the previous one."""
    first_fix = [ToolCall(id="t1", name="run_shell_command", input={"command": "rm -rf /var/log/old", "confirmed": False})]
    agent = FakeAgent(scripted_tool_calls=[first_fix, []])
    monitor = HealthMonitor(config, storage, agent)

    monitor._handle_problem("disk almost full", {})
    monitor._handle_problem("nginx is down", {})

    incidents = {i.description: i for i in storage.list_incidents(status="open")}
    assert incidents["disk almost full"].proposed_fix == "rm -rf /var/log/old"
    assert incidents["nginx is down"].proposed_fix is None
    assert agent.resets == 2


def test_monitor_builds_its_own_agent_when_none_given(config, storage, monkeypatch):
    built = []
    monkeypatch.setattr("jarvis.monitor.JarvisAgent", lambda cfg, st: built.append((cfg, st)) or "agent")

    monitor = HealthMonitor(config, storage)
    assert monitor.agent == "agent"
    assert built == [(config, storage)]


# -- incident notifications ----------------------------------------------


def test_incident_sms_contains_id_fix_and_reply_instructions(config, storage):
    fix = [ToolCall(id="t1", name="run_shell_command", input={"command": "systemctl restart nginx", "confirmed": False})]
    agent = FakeAgent(scripted_tool_calls=[fix])
    monitor = HealthMonitor(config, storage, agent)

    monitor._handle_problem("Service 'nginx' is not active (status: failed).", {})

    incident = storage.list_incidents(status="open")[0]
    assert len(agent.notifier.sent) == 1
    sms = agent.notifier.sent[0]
    assert f"incident #{incident.id}" in sms
    assert "systemctl restart nginx" in sms
    assert f"YES {incident.id}" in sms


def test_incident_without_fix_says_so_instead_of_yes_prompt(config, storage):
    agent = FakeAgent(scripted_tool_calls=[[]])
    monitor = HealthMonitor(config, storage, agent)

    monitor._handle_problem("mystery problem", {})

    sms = agent.notifier.sent[0]
    assert "couldn't determine a safe automatic fix" in sms
    assert "YES" not in sms


def test_urgent_problem_also_places_call(config, storage):
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)

    monitor._handle_problem("Service 'nginx' is not active (status: failed).", {}, urgent=True)

    assert len(agent.notifier.calls) == 1
    assert len(agent.notifier.sent) == 1


def test_service_down_is_urgent_but_disk_is_not(config, storage, monkeypatch):
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)
    monkeypatch.setattr(
        "jarvis.monitor.get_system_health",
        lambda services: {"disk": {"used_pct": 99.0}, "services": {"nginx": "failed"}},
    )

    monitor.check_once()

    # Disk (non-urgent) -> SMS only; nginx (urgent) -> SMS + call.
    assert len(agent.notifier.sent) == 2
    assert len(agent.notifier.calls) == 1
    assert "nginx" in agent.notifier.calls[0]


def test_notification_failure_does_not_lose_the_incident(config, storage):
    agent = FakeAgent()
    agent.notifier.fail = True
    monitor = HealthMonitor(config, storage, agent)

    monitor._handle_problem("disk almost full", {})

    # The incident is recorded even though the alert couldn't be sent.
    assert len(storage.list_incidents(status="open")) == 1


# -- due reminders -------------------------------------------------------


def test_due_reminder_is_sent_once(config, storage):
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)
    storage.add_reminder("call the ISP", due_at=time.time() - 10)

    monitor._check_due_reminders()
    monitor._check_due_reminders()

    assert agent.notifier.sent == ["Reminder: call the ISP"]


def test_future_reminder_is_not_sent(config, storage):
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)
    storage.add_reminder("dentist", due_at=time.time() + 3600)

    monitor._check_due_reminders()

    assert agent.notifier.sent == []


def test_failed_reminder_send_is_retried_next_pass(config, storage):
    agent = FakeAgent()
    agent.notifier.fail = True
    monitor = HealthMonitor(config, storage, agent)
    storage.add_reminder("water the plants", due_at=time.time() - 10)

    monitor._check_due_reminders()
    assert storage.list_due_reminders()  # still pending, not marked notified

    agent.notifier.fail = False
    monitor._check_due_reminders()
    assert agent.notifier.sent == ["Reminder: water the plants"]
    assert not storage.list_due_reminders()
