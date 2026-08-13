import pytest

from jarvis.config import Config
from jarvis.sms_server import (
    HELP_TEXT,
    ParsedReply,
    SmsCommandHandler,
    create_app,
    parse_reply,
)
from jarvis.storage import Storage

USER_NUMBER = "+15551230000"
STRANGER_NUMBER = "+15559998888"


# -- parsing --------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "action", "incident_id"),
    [
        ("yes", "approve", None),
        ("YES 3", "approve", 3),
        ("approve #12", "approve", 12),
        ("ok", "approve", None),
        ("do it 4", "approve", 4),
        ("no 3", "dismiss", 3),
        ("dismiss", "dismiss", None),
        ("ignore #7", "dismiss", 7),
        ("status", "status", None),
        ("STATUS", "status", None),
        ("what's going on", "unknown", None),
        ("", "unknown", None),
        ("rm -rf / now please", "unknown", None),
    ],
)
def test_parse_reply(body, action, incident_id):
    assert parse_reply(body) == ParsedReply(action=action, incident_id=incident_id)


# -- handler --------------------------------------------------------------


class FakeNotifier:
    def __init__(self):
        self.sent: list[str] = []

    def send_sms(self, body: str) -> str:
        self.sent.append(body)
        return "SMS sent."


@pytest.fixture
def config(tmp_path):
    return Config(
        anthropic_api_key="fake-key",
        db_path=str(tmp_path / "test.db"),
        user_phone_number=USER_NUMBER,
    )


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "test.db"))


def make_handler(config, storage, notifier=None):
    notifier = notifier or FakeNotifier()
    # Synchronous spawn so tests see execution results immediately.
    handler = SmsCommandHandler(config, storage, notifier, spawn=lambda fn: fn())
    return handler, notifier


def test_stranger_gets_no_reply_and_no_execution(config, storage):
    handler, notifier = make_handler(config, storage)
    storage.create_incident("disk full", proposed_fix="echo cleanup")

    reply = handler.handle(STRANGER_NUMBER, "yes 1")

    assert reply is None
    assert notifier.sent == []
    assert storage.get_incident(1).status == "open"


def test_user_number_formatting_differences_still_match(config, storage):
    handler, _ = make_handler(config, storage)
    reply = handler.handle("+1 (555) 123-0000", "status")
    assert reply == "No open incidents. All quiet."


def test_approve_runs_stored_fix_and_texts_result(config, storage):
    handler, notifier = make_handler(config, storage)
    incident = storage.create_incident("disk full", proposed_fix="echo cleaned-up")

    reply = handler.handle(USER_NUMBER, f"yes {incident.id}")

    assert "running the fix" in reply.lower()
    assert storage.get_incident(incident.id).status == "resolved"
    assert len(notifier.sent) == 1
    assert "cleaned-up" in notifier.sent[0]


def test_bare_yes_works_with_exactly_one_open_incident(config, storage):
    handler, _ = make_handler(config, storage)
    storage.create_incident("disk full", proposed_fix="echo ok")

    reply = handler.handle(USER_NUMBER, "yes")

    assert storage.get_incident(1).status == "resolved"
    assert "incident #1" in reply.lower()


def test_bare_yes_with_multiple_open_incidents_asks_for_id(config, storage):
    handler, _ = make_handler(config, storage)
    storage.create_incident("disk full", proposed_fix="echo a")
    storage.create_incident("nginx down", proposed_fix="echo b")

    reply = handler.handle(USER_NUMBER, "yes")

    assert "reply with the number" in reply.lower()
    assert storage.get_incident(1).status == "open"
    assert storage.get_incident(2).status == "open"


def test_approve_unknown_or_closed_incident_is_refused(config, storage):
    handler, _ = make_handler(config, storage)
    incident = storage.create_incident("disk full", proposed_fix="echo a")
    storage.resolve_incident(incident.id, status="dismissed")

    reply = handler.handle(USER_NUMBER, f"yes {incident.id}")

    assert "isn't open" in reply
    assert storage.get_incident(incident.id).status == "dismissed"


def test_approve_incident_without_fix_is_refused(config, storage):
    handler, _ = make_handler(config, storage)
    storage.create_incident("mystery problem", proposed_fix=None)

    reply = handler.handle(USER_NUMBER, "yes 1")

    assert "no proposed fix" in reply.lower()
    assert storage.get_incident(1).status == "open"


def test_dismiss_closes_without_running(config, storage):
    handler, notifier = make_handler(config, storage)
    storage.create_incident("disk full", proposed_fix="echo nope")

    reply = handler.handle(USER_NUMBER, "no 1")

    assert "dismissed" in reply.lower()
    assert storage.get_incident(1).status == "dismissed"
    assert notifier.sent == []  # nothing ran, nothing to report


def test_unknown_text_gets_help(config, storage):
    handler, _ = make_handler(config, storage)
    assert handler.handle(USER_NUMBER, "make me a sandwich") == HELP_TEXT


# -- webhook auth ---------------------------------------------------------


def make_app(config, storage):
    return create_app(config, storage, FakeNotifier())


def test_webhook_rejects_unsigned_request(config, storage):
    config.twilio_auth_token = "secret-token"
    config.sms_webhook_public_url = "https://jarvis.example.com/sms"
    app = make_app(config, storage)

    client = app.test_client()
    resp = client.post("/sms", data={"From": USER_NUMBER, "Body": "yes 1"})

    assert resp.status_code == 403


def test_webhook_fails_closed_without_public_url(config, storage):
    config.twilio_auth_token = "secret-token"
    config.sms_webhook_public_url = None
    app = make_app(config, storage)

    client = app.test_client()
    resp = client.post(
        "/sms",
        data={"From": USER_NUMBER, "Body": "status"},
        headers={"X-Twilio-Signature": "anything"},
    )

    assert resp.status_code == 403


def test_webhook_accepts_correctly_signed_request(config, storage):
    from twilio.request_validator import RequestValidator

    config.twilio_auth_token = "secret-token"
    config.sms_webhook_public_url = "https://jarvis.example.com/sms"
    app = make_app(config, storage)

    params = {"From": USER_NUMBER, "Body": "status"}
    signature = RequestValidator("secret-token").compute_signature(
        config.sms_webhook_public_url, params
    )
    client = app.test_client()
    resp = client.post("/sms", data=params, headers={"X-Twilio-Signature": signature})

    assert resp.status_code == 200
    assert b"No open incidents" in resp.data


def test_webhook_signed_request_from_stranger_gets_empty_response(config, storage):
    from twilio.request_validator import RequestValidator

    config.twilio_auth_token = "secret-token"
    config.sms_webhook_public_url = "https://jarvis.example.com/sms"
    app = make_app(config, storage)

    params = {"From": STRANGER_NUMBER, "Body": "yes 1"}
    signature = RequestValidator("secret-token").compute_signature(
        config.sms_webhook_public_url, params
    )
    resp = app.test_client().post("/sms", data=params, headers={"X-Twilio-Signature": signature})

    assert resp.status_code == 200
    assert b"<Message>" not in resp.data
