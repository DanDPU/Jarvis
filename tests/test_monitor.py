import time

import pytest
import requests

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
        self.channel = FakeChannel()

    def reset(self):
        self.resets += 1
        self.messages = []

    def send(self, text: str) -> str:
        self.prompts.append(text)
        tool_calls = self._scripted.pop(0) if self._scripted else []
        self.messages.append(Msg(role="user", content=text))
        self.messages.append(Msg(role="assistant", content="diagnosis", tool_calls=tool_calls))
        return "diagnosis"


class FakeChannel:
    def __init__(self, fail=False):
        self.sent: list[str] = []
        self.calls: list[str] = []
        self.fail = fail

    def send(self, body: str) -> str:
        if self.fail:
            raise RuntimeError("twilio down")
        self.sent.append(body)
        return "SMS sent."

    def call(self, message: str) -> str:
        self.calls.append(message)
        return "Call placed."


@pytest.fixture
def config(tmp_path):
    return Config(
        anthropic_api_key="fake-key",
        db_path=str(tmp_path / "test.db"),
        monitor_disk_threshold_pct=90,
        monitor_memory_threshold_pct=90,
    )


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "test.db"))


def test_monitor_records_incident_with_proposed_fix(config, storage, monkeypatch):
    fix = [ToolCall(id="t1", name="run_shell_command", input={"command": "df -h", "confirmed": False})]
    agent = FakeAgent(scripted_tool_calls=[fix])
    monitor = HealthMonitor(config, storage, agent)
    monkeypatch.setattr("jarvis.monitor.get_system_health", lambda services: health_with(disk_pct=95.0))

    monitor.check_once()

    incidents = storage.list_incidents(status="open")
    assert len(incidents) == 1
    assert incidents[0].proposed_fix == "df -h"
    assert incidents[0].problem_key == "disk"


def test_monitor_does_not_reopen_the_same_problem(config, storage, monkeypatch):
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)
    monkeypatch.setattr("jarvis.monitor.get_system_health", lambda services: health_with(disk_pct=95.0))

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


# -- dedup on stable problem key -----------------------------------------


def health_with(disk_pct=10.0, mem_pct=10.0, services=None):
    return {
        "disk": {"used_pct": disk_pct},
        "memory": {"used_pct": mem_pct},
        "services": services or {},
    }


def test_drifting_disk_percentage_does_not_reopen_the_incident(config, storage, monkeypatch):
    """The regression that matters: description text changes every check, the
    problem does not. Deduping on description would alert on every pass."""
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)

    readings = [91.0, 91.3, 92.7, 91.1]
    for pct in readings:
        monkeypatch.setattr(
            "jarvis.monitor.get_system_health", lambda services, p=pct: health_with(disk_pct=p)
        )
        monitor.check_once()

    assert len(storage.list_incidents(status="open")) == 1
    assert len(agent.channel.sent) == 1  # alerted once, not four times


def test_incident_auto_resolves_when_problem_clears(config, storage, monkeypatch):
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)

    monkeypatch.setattr(
        "jarvis.monitor.get_system_health", lambda services: health_with(services={"nginx": "failed"})
    )
    monitor.check_once()
    incident = storage.list_incidents(status="open")[0]

    monkeypatch.setattr(
        "jarvis.monitor.get_system_health", lambda services: health_with(services={"nginx": "active"})
    )
    monitor.check_once()

    assert storage.get_incident(incident.id).status == "auto_resolved"
    assert any("resolved on its own" in s for s in agent.channel.sent)


def test_same_problem_alerts_again_after_it_recurs(config, storage, monkeypatch):
    """A stale open incident must not permanently mute a recurring problem."""
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)

    def set_status(status):
        monkeypatch.setattr(
            "jarvis.monitor.get_system_health",
            lambda services: health_with(services={"nginx": status}),
        )

    set_status("failed")
    monitor.check_once()
    set_status("active")
    monitor.check_once()
    set_status("failed")
    monitor.check_once()

    assert len(storage.list_incidents(status="open")) == 1
    outage_alerts = [s for s in agent.channel.sent if "not active" in s and "resolved" not in s]
    assert len(outage_alerts) == 2


def test_hysteresis_keeps_incident_open_just_below_threshold(config, storage, monkeypatch):
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)
    config.monitor_disk_threshold_pct = 90

    monkeypatch.setattr("jarvis.monitor.get_system_health", lambda services: health_with(disk_pct=91.0))
    monitor.check_once()
    incident = storage.list_incidents(status="open")[0]

    # Dips just under the line but inside the hysteresis band: still open.
    monkeypatch.setattr("jarvis.monitor.get_system_health", lambda services: health_with(disk_pct=88.0))
    monitor.check_once()
    assert storage.get_incident(incident.id).status == "open"

    # Well clear of the line: resolved.
    monkeypatch.setattr("jarvis.monitor.get_system_health", lambda services: health_with(disk_pct=70.0))
    monitor.check_once()
    assert storage.get_incident(incident.id).status == "auto_resolved"


def test_disk_recovery_is_not_texted(config, storage, monkeypatch):
    """Recovery texts are for outages the user was called about, not disk noise."""
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)

    monkeypatch.setattr("jarvis.monitor.get_system_health", lambda services: health_with(disk_pct=95.0))
    monitor.check_once()
    monkeypatch.setattr("jarvis.monitor.get_system_health", lambda services: health_with(disk_pct=40.0))
    monitor.check_once()

    assert not any("resolved on its own" in s for s in agent.channel.sent)


# -- memory and HTTP checks ----------------------------------------------


def test_memory_over_threshold_is_flagged(config, storage):
    config.monitor_memory_threshold_pct = 90
    monitor = HealthMonitor(config, storage, FakeAgent())

    problems, keys = monitor._scan(health_with(mem_pct=96.0))

    assert [p.key for p in problems] == ["memory"]
    assert "memory" in keys


def test_missing_memory_reading_is_not_a_problem(config, storage):
    monitor = HealthMonitor(config, storage, FakeAgent())
    problems, keys = monitor._scan({"disk": {"used_pct": 1.0}, "memory": None, "services": {}})
    assert problems == []
    assert "memory" not in keys


def test_http_probe_flags_bad_status_and_connection_errors(config, storage, monkeypatch):
    config.monitor_http_urls = ["https://example.com"]
    monitor = HealthMonitor(config, storage, FakeAgent())

    class Resp:
        status_code = 503

    monkeypatch.setattr("jarvis.monitor.requests.get", lambda url, timeout: Resp())
    problems, _ = monitor._scan(health_with())
    assert "503" in problems[0].description
    assert problems[0].urgent is True

    def boom(url, timeout):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr("jarvis.monitor.requests.get", boom)
    problems, _ = monitor._scan(health_with())
    assert "ConnectionError" in problems[0].description


def test_healthy_http_endpoint_is_not_a_problem(config, storage, monkeypatch):
    config.monitor_http_urls = ["https://example.com"]
    monitor = HealthMonitor(config, storage, FakeAgent())

    class Resp:
        status_code = 200

    monkeypatch.setattr("jarvis.monitor.requests.get", lambda url, timeout: Resp())
    problems, keys = monitor._scan(health_with())
    assert problems == []
    assert keys == set()


# -- incident notifications ----------------------------------------------


def test_incident_sms_contains_id_fix_and_reply_instructions(config, storage):
    fix = [ToolCall(id="t1", name="run_shell_command", input={"command": "systemctl restart nginx", "confirmed": False})]
    agent = FakeAgent(scripted_tool_calls=[fix])
    monitor = HealthMonitor(config, storage, agent)

    monitor._handle_problem("Service 'nginx' is not active (status: failed).", {})

    incident = storage.list_incidents(status="open")[0]
    assert len(agent.channel.sent) == 1
    sms = agent.channel.sent[0]
    assert f"incident #{incident.id}" in sms
    assert "systemctl restart nginx" in sms
    assert f"YES {incident.id}" in sms


def test_incident_without_fix_says_so_instead_of_yes_prompt(config, storage):
    agent = FakeAgent(scripted_tool_calls=[[]])
    monitor = HealthMonitor(config, storage, agent)

    monitor._handle_problem("mystery problem", {})

    sms = agent.channel.sent[0]
    assert "couldn't determine a safe automatic fix" in sms
    assert "YES" not in sms


def test_urgent_problem_also_places_call(config, storage):
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)

    monitor._handle_problem("Service 'nginx' is not active (status: failed).", {}, urgent=True)

    assert len(agent.channel.calls) == 1
    assert len(agent.channel.sent) == 1


def test_service_down_is_urgent_but_disk_is_not(config, storage, monkeypatch):
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)
    monkeypatch.setattr(
        "jarvis.monitor.get_system_health",
        lambda services: {"disk": {"used_pct": 99.0}, "services": {"nginx": "failed"}},
    )

    monitor.check_once()

    # Disk (non-urgent) -> SMS only; nginx (urgent) -> SMS + call.
    assert len(agent.channel.sent) == 2
    assert len(agent.channel.calls) == 1
    assert "nginx" in agent.channel.calls[0]


def test_notification_failure_does_not_lose_the_incident(config, storage):
    agent = FakeAgent()
    agent.channel.fail = True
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

    assert agent.channel.sent == ["Reminder: call the ISP"]


def test_future_reminder_is_not_sent(config, storage):
    agent = FakeAgent()
    monitor = HealthMonitor(config, storage, agent)
    storage.add_reminder("dentist", due_at=time.time() + 3600)

    monitor._check_due_reminders()

    assert agent.channel.sent == []


def test_failed_reminder_send_is_retried_next_pass(config, storage):
    agent = FakeAgent()
    agent.channel.fail = True
    monitor = HealthMonitor(config, storage, agent)
    storage.add_reminder("water the plants", due_at=time.time() - 10)

    monitor._check_due_reminders()
    assert storage.list_due_reminders()  # still pending, not marked notified

    agent.channel.fail = False
    monitor._check_due_reminders()
    assert agent.channel.sent == ["Reminder: water the plants"]
    assert not storage.list_due_reminders()


# -- degraded mode (no LLM configured) ------------------------------------


def test_monitor_still_reports_problems_without_an_llm(config, storage, monkeypatch):
    """Losing diagnosis is acceptable; losing the alert entirely is not."""
    config.anthropic_api_key = None
    channel = FakeChannel()
    monitor = HealthMonitor(config, storage, channel=channel)
    monkeypatch.setattr("jarvis.monitor.get_system_health", lambda s: health_with(disk_pct=95.0))

    monitor.check_once()

    incidents = storage.list_incidents(status="open")
    assert len(incidents) == 1
    assert incidents[0].proposed_fix is None
    assert "No diagnosis available" in incidents[0].diagnosis
    assert len(channel.sent) == 1


def test_monitor_builds_its_agent_lazily(config, storage, monkeypatch):
    """Constructing the monitor must not require a working LLM."""
    built = []
    monkeypatch.setattr(
        "jarvis.monitor.JarvisAgent",
        lambda cfg, st: built.append(1) or FakeAgent(),
    )
    monitor = HealthMonitor(config, storage, channel=FakeChannel())
    assert built == []  # not built at construction
    assert monitor.agent is not None
    assert built == [1]
    monitor.agent  # cached, not rebuilt
    assert built == [1]


def test_reminders_still_fire_without_an_llm(config, storage):
    config.anthropic_api_key = None
    channel = FakeChannel()
    monitor = HealthMonitor(config, storage, channel=channel)
    storage.add_reminder("water the plants", due_at=time.time() - 10)

    monitor._check_due_reminders()
    assert channel.sent == ["Reminder: water the plants"]
