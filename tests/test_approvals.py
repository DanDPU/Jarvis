"""Approval logic, exercised through every channel so they can't drift apart."""
import pytest

from jarvis.approvals import HELP_TEXT, ApprovalHandler, ParsedReply, parse_reply
from jarvis.channels.telegram_channel import TelegramChannel
from jarvis.channels.twilio_channel import TwilioChannel
from jarvis.storage import Storage

USER_NUMBER = "+15551230000"
STRANGER_NUMBER = "+15559998888"
USER_CHAT_ID = "424242"
STRANGER_CHAT_ID = "999999"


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


# -- handler, across channels ---------------------------------------------


class RecordingChannel:
    """Wraps a real channel so authorization is exercised, but sends are captured."""

    def __init__(self, inner):
        self.inner = inner
        self.sent: list[str] = []

    name = "recording"

    def send(self, text: str) -> str:
        self.sent.append(text)
        return "sent"

    def call(self, text: str) -> str:
        return self.send(text)

    def is_authorized(self, sender: str) -> bool:
        return self.inner.is_authorized(sender)


@pytest.fixture(params=["twilio", "telegram"])
def channel_case(request):
    """Each case: (channel, authorized_sender, unauthorized_sender)."""
    if request.param == "twilio":
        inner = TwilioChannel("sid", "token", "+15550000000", USER_NUMBER)
        return RecordingChannel(inner), USER_NUMBER, STRANGER_NUMBER
    inner = TelegramChannel("bot-token", USER_CHAT_ID)
    return RecordingChannel(inner), USER_CHAT_ID, STRANGER_CHAT_ID


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "test.db"))


def make_handler(storage, channel):
    return ApprovalHandler(storage, channel, spawn=lambda fn: fn())


def test_stranger_gets_no_reply_and_no_execution(storage, channel_case):
    channel, _, stranger = channel_case
    handler = make_handler(storage, channel)
    storage.create_incident("disk full", proposed_fix="echo cleanup")

    assert handler.handle(stranger, "yes 1") is None
    assert channel.sent == []
    assert storage.get_incident(1).status == "open"


def test_approve_runs_stored_fix_and_reports_result(storage, channel_case):
    channel, user, _ = channel_case
    handler = make_handler(storage, channel)
    incident = storage.create_incident("disk full", proposed_fix="echo cleaned-up")

    reply = handler.handle(user, f"yes {incident.id}")

    assert "running the fix" in reply.lower()
    assert storage.get_incident(incident.id).status == "resolved"
    assert len(channel.sent) == 1
    assert "cleaned-up" in channel.sent[0]


def test_bare_yes_works_with_exactly_one_open_incident(storage, channel_case):
    channel, user, _ = channel_case
    handler = make_handler(storage, channel)
    storage.create_incident("disk full", proposed_fix="echo ok")

    reply = handler.handle(user, "yes")
    assert storage.get_incident(1).status == "resolved"
    assert "incident #1" in reply.lower()


def test_bare_yes_with_multiple_open_incidents_asks_for_id(storage, channel_case):
    channel, user, _ = channel_case
    handler = make_handler(storage, channel)
    storage.create_incident("disk full", proposed_fix="echo a")
    storage.create_incident("nginx down", proposed_fix="echo b")

    reply = handler.handle(user, "yes")

    assert "reply with the number" in reply.lower()
    assert storage.get_incident(1).status == "open"
    assert storage.get_incident(2).status == "open"


def test_approve_closed_incident_is_refused(storage, channel_case):
    channel, user, _ = channel_case
    handler = make_handler(storage, channel)
    incident = storage.create_incident("disk full", proposed_fix="echo a")
    storage.resolve_incident(incident.id, status="dismissed")

    reply = handler.handle(user, f"yes {incident.id}")
    assert "isn't open" in reply
    assert storage.get_incident(incident.id).status == "dismissed"


def test_approve_incident_without_fix_is_refused(storage, channel_case):
    channel, user, _ = channel_case
    handler = make_handler(storage, channel)
    storage.create_incident("mystery problem", proposed_fix=None)

    reply = handler.handle(user, "yes 1")
    assert "no proposed fix" in reply.lower()
    assert storage.get_incident(1).status == "open"


def test_dismiss_closes_without_running(storage, channel_case):
    channel, user, _ = channel_case
    handler = make_handler(storage, channel)
    storage.create_incident("disk full", proposed_fix="echo nope")

    reply = handler.handle(user, "no 1")
    assert "dismissed" in reply.lower()
    assert storage.get_incident(1).status == "dismissed"
    assert channel.sent == []


def test_status_lists_open_incidents(storage, channel_case):
    channel, user, _ = channel_case
    handler = make_handler(storage, channel)
    storage.create_incident("disk full", proposed_fix="echo a")

    reply = handler.handle(user, "status")
    assert "#1" in reply and "disk full" in reply


def test_unknown_text_gets_help(storage, channel_case):
    channel, user, _ = channel_case
    handler = make_handler(storage, channel)
    assert handler.handle(user, "make me a sandwich") == HELP_TEXT


def test_phone_number_formatting_differences_still_match(storage):
    channel = RecordingChannel(TwilioChannel("sid", "token", "+15550000000", USER_NUMBER))
    handler = make_handler(storage, channel)
    assert handler.handle("+1 (555) 123-0000", "status") == "No open incidents. All quiet."
