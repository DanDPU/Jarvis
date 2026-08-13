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
        self.fail = fail

    def send_sms(self, body: str) -> str:
        if self.fail:
            raise RuntimeError("twilio down")
        self.sent.append(body)
        return "SMS sent."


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
