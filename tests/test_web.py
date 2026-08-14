import json

import pytest

from jarvis.config import Config
from jarvis.storage import Storage
from jarvis.web.server import check_bind_safety, create_app, is_local_bind

TOKEN = "s3cret-token"


class FakeAgent:
    def __init__(self):
        self.sent = []

    def send(self, text):
        self.sent.append(text)
        return f"echo: {text}"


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


def client_for(config, storage, agent=None):
    return create_app(config, storage, agent or FakeAgent()).test_client()


# -- bind safety ----------------------------------------------------------


def test_local_bind_detection():
    assert is_local_bind("127.0.0.1")
    assert is_local_bind("localhost")
    assert not is_local_bind("0.0.0.0")
    assert not is_local_bind("192.168.1.50")


def test_exposed_bind_without_a_token_is_refused(config, storage):
    """The approve button runs shell commands; it must not be exposed unprotected."""
    config.web_host = "0.0.0.0"
    config.web_token = None
    with pytest.raises(RuntimeError, match="WEB_TOKEN"):
        check_bind_safety(config)
    with pytest.raises(RuntimeError):
        create_app(config, storage)


def test_exposed_bind_with_a_token_is_allowed(config, storage):
    config.web_host = "0.0.0.0"
    config.web_token = TOKEN
    check_bind_safety(config)  # must not raise


def test_localhost_without_a_token_is_fine(config, storage):
    check_bind_safety(config)
    assert client_for(config, storage).get("/api/health").status_code == 200


# -- token auth -----------------------------------------------------------


def test_requests_without_the_token_are_rejected(config, storage):
    config.web_token = TOKEN
    resp = client_for(config, storage).get("/api/state")
    assert resp.status_code == 401


def test_wrong_token_is_rejected(config, storage):
    config.web_token = TOKEN
    resp = client_for(config, storage).get("/api/state", headers={"X-Jarvis-Token": "guess"})
    assert resp.status_code == 401


def test_token_accepted_by_header_and_query(config, storage):
    config.web_token = TOKEN
    client = client_for(config, storage)
    assert client.get("/api/state", headers={"X-Jarvis-Token": TOKEN}).status_code == 200
    assert client.get(f"/api/state?token={TOKEN}").status_code == 200


def test_loading_the_page_with_a_token_sets_a_cookie(config, storage):
    config.web_token = TOKEN
    resp = client_for(config, storage).get(f"/?token={TOKEN}")
    assert resp.status_code == 200
    assert "jarvis_token" in resp.headers.get("Set-Cookie", "")


def test_approve_is_also_behind_the_token(config, storage):
    """The dangerous endpoint must not be reachable when auth is on."""
    config.web_token = TOKEN
    incident = storage.create_incident("disk full", proposed_fix="echo nope")
    resp = client_for(config, storage).post(f"/api/incidents/{incident.id}/approve")
    assert resp.status_code == 401
    assert storage.get_incident(incident.id).status == "open"


# -- state ----------------------------------------------------------------


def test_state_reports_incidents_reminders_and_health(config, storage):
    storage.create_incident("disk full", diagnosis="d", proposed_fix="echo hi", problem_key="disk")
    storage.add_reminder("call the ISP")

    data = client_for(config, storage).get("/api/state").get_json()

    assert data["incidents"][0]["proposed_fix"] == "echo hi"
    assert data["incidents"][0]["problem_key"] == "disk"
    assert data["reminders"][0]["text"] == "call the ISP"
    assert "disk" in data["health"]
    assert data["thresholds"]["disk"] == 90


def test_resolved_incidents_are_not_listed(config, storage):
    incident = storage.create_incident("old", proposed_fix="echo x")
    storage.resolve_incident(incident.id)
    assert client_for(config, storage).get("/api/state").get_json()["incidents"] == []


# -- actions --------------------------------------------------------------


def test_approve_runs_the_stored_fix(config, storage):
    incident = storage.create_incident("disk full", proposed_fix="echo cleaned-up")
    resp = client_for(config, storage).post(f"/api/incidents/{incident.id}/approve")

    assert resp.status_code == 200
    assert "cleaned-up" in resp.get_json()["output"]
    assert storage.get_incident(incident.id).status == "resolved"


def test_approving_a_closed_incident_does_not_run_anything(config, storage):
    incident = storage.create_incident("disk full", proposed_fix="echo should-not-run")
    storage.resolve_incident(incident.id, status="dismissed")

    output = client_for(config, storage).post(
        f"/api/incidents/{incident.id}/approve"
    ).get_json()["output"]

    assert "not open" in output
    assert "should-not-run" not in output


def test_dismiss_closes_without_running(config, storage):
    incident = storage.create_incident("disk full", proposed_fix="echo nope")
    resp = client_for(config, storage).post(f"/api/incidents/{incident.id}/dismiss")

    assert resp.get_json()["dismissed"] is True
    assert storage.get_incident(incident.id).status == "dismissed"


# -- chat -----------------------------------------------------------------


def test_chat_reaches_the_agent(config, storage):
    agent = FakeAgent()
    resp = client_for(config, storage, agent).post("/api/chat", json={"message": "hello"})

    assert resp.get_json()["reply"] == "echo: hello"
    assert agent.sent == ["hello"]


def test_empty_chat_message_is_rejected(config, storage):
    resp = client_for(config, storage).post("/api/chat", json={"message": "   "})
    assert resp.status_code == 400


# -- page -----------------------------------------------------------------


def test_dashboard_page_renders(config, storage):
    resp = client_for(config, storage).get("/")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "<title>JARVIS</title>" in body
    assert "/api/state" in body


# -- caching, history, and the event stream -------------------------------


def test_health_is_cached_between_calls(config, monkeypatch):
    from jarvis.web.state import HealthCache

    calls = []
    monkeypatch.setattr(
        "jarvis.web.state.get_system_health",
        lambda services: calls.append(1) or {"disk": {"used_pct": 1.0}},
    )
    cache = HealthCache(config, ttl=60)
    cache.get()
    cache.get()
    cache.get()
    # Health shells out to systemctl; with a stream open it must not run per read.
    assert len(calls) == 1


def test_expired_health_cache_refetches(config, monkeypatch):
    from jarvis.web.state import HealthCache

    calls = []
    monkeypatch.setattr(
        "jarvis.web.state.get_system_health",
        lambda services: calls.append(1) or {"disk": {"used_pct": 1.0}},
    )
    cache = HealthCache(config, ttl=0)
    cache.get()
    cache.get()
    assert len(calls) == 2


def test_metric_history_records_and_caps():
    from jarvis.web.state import MetricHistory

    history = MetricHistory(maxlen=3)
    for pct in (10.0, 20.0, 30.0, 40.0):
        history.record({"disk": {"used_pct": pct}, "memory": {"used_pct": pct / 2}})

    series = history.series()
    assert len(series) == 3  # oldest dropped
    assert [s["disk"] for s in series] == [20.0, 30.0, 40.0]
    assert series[-1]["memory"] == 20.0


def test_history_tolerates_missing_readings():
    from jarvis.web.state import MetricHistory

    history = MetricHistory()
    history.record({"disk": {}, "memory": None})
    assert history.series()[0]["disk"] is None


def test_state_includes_history_activity_and_watch_list(config, storage):
    config.monitor_services = ["nginx"]
    config.monitor_http_urls = ["https://example.com"]
    incident = storage.create_incident("old thing", proposed_fix="echo x")
    storage.resolve_incident(incident.id, status="auto_resolved")

    data = client_for(config, storage).get("/api/state").get_json()

    assert data["incidents"] == []  # resolved, so not open
    assert data["activity"][0]["status"] == "auto_resolved"
    assert data["watching"]["services"] == ["nginx"]
    assert data["watching"]["urls"] == ["https://example.com"]
    assert len(data["history"]) >= 1  # seeded at startup


def test_event_stream_sends_state(config, storage):
    client = client_for(config, storage)
    storage.create_incident("disk full", proposed_fix="echo hi")

    resp = client.get("/api/events", buffered=False)
    assert resp.status_code == 200
    assert resp.headers["Content-Type"].startswith("text/event-stream")

    # Pull just the first pushed event, then close the stream.
    chunks = ""
    for chunk in resp.response:
        chunks += chunk.decode()
        if "\n\n" in chunks:
            break
    resp.close()

    assert "event: state" in chunks
    payload = json.loads(chunks.split("data: ", 1)[1].split("\n\n", 1)[0])
    assert payload["incidents"][0]["description"] == "disk full"


def test_event_stream_requires_the_token(config, storage):
    config.web_token = TOKEN
    assert client_for(config, storage).get("/api/events").status_code == 401


# -- degraded mode (no LLM configured) ------------------------------------


def test_dashboard_serves_without_an_api_key(config, storage):
    """Watching a machine shouldn't require billing to be set up."""
    config.anthropic_api_key = None
    app = create_app(config, storage)  # must not raise

    client = app.test_client()
    assert client.get("/").status_code == 200
    assert client.get("/api/state").status_code == 200


def test_chat_reports_why_it_is_unavailable(config, storage):
    config.anthropic_api_key = None
    client = create_app(config, storage).test_client()

    resp = client.post("/api/chat", json={"message": "hello"})
    assert resp.status_code == 503
    assert "ANTHROPIC_API_KEY" in resp.get_json()["error"]
