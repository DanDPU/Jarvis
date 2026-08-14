import pytest
import requests

from jarvis.approvals import ApprovalHandler
from jarvis.channels import (
    CompositeChannel,
    LoggingChannel,
    build_channel,
    iter_channels,
)
from jarvis.channels.telegram_channel import TelegramChannel, extract_message
from jarvis.channels.twilio_channel import TwilioChannel
from jarvis.config import Config
from jarvis.storage import Storage
from jarvis.telegram_listener import TelegramListener

CHAT_ID = "424242"
TOKEN = "bot-token"


# -- selection ------------------------------------------------------------


def test_auto_combines_both_when_both_are_configured():
    """Messages should go out free over Telegram, but urgent alerts should still
    be able to ring a phone."""
    config = Config(
        telegram_bot_token=TOKEN,
        telegram_chat_id=CHAT_ID,
        twilio_account_sid="sid",
        twilio_auth_token="tok",
        twilio_from_number="+15550000000",
        user_phone_number="+15551230000",
    )
    channel = build_channel(config)
    assert isinstance(channel, CompositeChannel)
    assert isinstance(channel.primary, TelegramChannel)
    assert channel.supports_voice


def test_auto_uses_telegram_alone_when_twilio_is_absent():
    config = Config(telegram_bot_token=TOKEN, telegram_chat_id=CHAT_ID)
    assert isinstance(build_channel(config), TelegramChannel)


def test_auto_falls_back_to_twilio():
    config = Config(
        twilio_account_sid="sid",
        twilio_auth_token="tok",
        twilio_from_number="+15550000000",
        user_phone_number="+15551230000",
    )
    assert isinstance(build_channel(config), TwilioChannel)


def test_auto_falls_back_to_logging_when_nothing_configured():
    assert isinstance(build_channel(Config()), LoggingChannel)


def test_explicit_choice_is_honored_even_if_unconfigured():
    assert isinstance(build_channel(Config(notify_channel="telegram")), TelegramChannel)
    assert isinstance(build_channel(Config(notify_channel="twilio")), TwilioChannel)
    assert isinstance(build_channel(Config(notify_channel="none")), LoggingChannel)


def test_invalid_channel_name_is_rejected():
    with pytest.raises(RuntimeError, match="Invalid NOTIFY_CHANNEL"):
        build_channel(Config(notify_channel="carrier-pigeon"))


def test_logging_channel_authorizes_nobody():
    """With no channel there is no trusted sender, so nothing may approve fixes."""
    channel = LoggingChannel()
    assert channel.is_authorized("anyone") is False
    assert "logged" in channel.send("hi")


# -- combined channels ----------------------------------------------------


class StubMember:
    def __init__(self, name, supports_voice=False, authorized=(), fail_call=False):
        self.name = name
        self.supports_voice = supports_voice
        self._authorized = set(authorized)
        self.fail_call = fail_call
        self.sent: list[str] = []
        self.called: list[str] = []

    def send(self, text):
        self.sent.append(text)
        return "sent"

    def call(self, text):
        if self.fail_call:
            raise RuntimeError("carrier down")
        self.called.append(text)
        return "called"

    def is_authorized(self, sender):
        return sender in self._authorized


def test_combined_parses_plus_syntax():
    config = Config(
        notify_channel="telegram+twilio",
        telegram_bot_token=TOKEN,
        telegram_chat_id=CHAT_ID,
        twilio_account_sid="sid",
        twilio_auth_token="tok",
        twilio_from_number="+15550000000",
        user_phone_number="+15551230000",
    )
    channel = build_channel(config)
    assert [c.name for c in channel.members()] == ["telegram", "twilio"]


def test_combined_order_decides_which_carries_messages():
    config = Config(
        notify_channel="twilio+telegram",
        telegram_bot_token=TOKEN,
        telegram_chat_id=CHAT_ID,
        twilio_account_sid="sid",
        twilio_auth_token="tok",
        twilio_from_number="+15550000000",
        user_phone_number="+15551230000",
    )
    assert build_channel(config).primary.name == "twilio"


def test_combined_rejects_an_unknown_member():
    with pytest.raises(RuntimeError, match="Invalid NOTIFY_CHANNEL"):
        build_channel(Config(notify_channel="telegram+smoke-signals"))


def test_messages_go_to_the_primary_only():
    telegram, twilio = StubMember("telegram"), StubMember("twilio", supports_voice=True)
    CompositeChannel([telegram, twilio]).send("disk is filling up")

    assert telegram.sent == ["disk is filling up"]
    assert twilio.sent == []  # no duplicate, no SMS cost


def test_urgent_calls_route_to_the_voice_capable_member():
    telegram, twilio = StubMember("telegram"), StubMember("twilio", supports_voice=True)
    CompositeChannel([telegram, twilio]).call("nginx is down")

    assert twilio.called == ["nginx is down"]
    assert telegram.called == []


def test_call_falls_back_to_primary_when_the_phone_call_fails():
    """A failed call must not lose the alert."""
    telegram = StubMember("telegram")
    twilio = StubMember("twilio", supports_voice=True, fail_call=True)
    CompositeChannel([telegram, twilio]).call("nginx is down")

    assert telegram.called == ["nginx is down"]


def test_call_uses_primary_escalation_when_nothing_can_dial():
    telegram = StubMember("telegram")
    CompositeChannel([telegram]).call("nginx is down")
    assert telegram.called == ["nginx is down"]


def test_replies_are_accepted_from_any_member():
    telegram = StubMember("telegram", authorized={CHAT_ID})
    twilio = StubMember("twilio", supports_voice=True, authorized={"+15551230000"})
    channel = CompositeChannel([telegram, twilio])

    assert channel.is_authorized(CHAT_ID)
    assert channel.is_authorized("+15551230000")
    assert not channel.is_authorized("+15559998888")


def test_supports_voice_reflects_members():
    assert not CompositeChannel([StubMember("telegram")]).supports_voice
    assert CompositeChannel([StubMember("t"), StubMember("w", supports_voice=True)]).supports_voice


def test_composite_needs_at_least_one_member():
    with pytest.raises(ValueError):
        CompositeChannel([])


def test_iter_channels_flattens_and_passes_through():
    a, b = StubMember("a"), StubMember("b")
    assert iter_channels(CompositeChannel([a, b])) == [a, b]
    assert iter_channels(a) == [a]


# -- telegram -------------------------------------------------------------


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"status {self.status_code}")


def test_telegram_send_posts_to_the_right_chat(monkeypatch):
    channel = TelegramChannel(TOKEN, CHAT_ID)
    captured = {}

    def fake_post(url, json, timeout):
        captured["url"] = url
        captured["json"] = json
        return FakeResponse({"ok": True})

    monkeypatch.setattr("jarvis.channels.telegram_channel.requests.post", fake_post)
    channel.send("hello")

    assert captured["url"].endswith(f"/bot{TOKEN}/sendMessage")
    assert captured["json"] == {"chat_id": CHAT_ID, "text": "hello"}


def test_telegram_truncates_overlong_messages(monkeypatch):
    channel = TelegramChannel(TOKEN, CHAT_ID)
    captured = {}
    monkeypatch.setattr(
        "jarvis.channels.telegram_channel.requests.post",
        lambda url, json, timeout: captured.update(json) or FakeResponse({"ok": True}),
    )
    channel.send("x" * 9000)
    assert len(captured["text"]) <= 4000


def test_telegram_call_escalates_visibly(monkeypatch):
    channel = TelegramChannel(TOKEN, CHAT_ID)
    sent = []
    monkeypatch.setattr(
        "jarvis.channels.telegram_channel.requests.post",
        lambda url, json, timeout: sent.append(json["text"]) or FakeResponse({"ok": True}),
    )
    channel.call("nginx is down")
    assert "URGENT" in sent[0]
    assert "nginx is down" in sent[0]


def test_telegram_unconfigured_logs_instead_of_raising():
    assert "not configured" in TelegramChannel(None, None).send("hi")


def test_telegram_authorizes_only_the_configured_chat():
    channel = TelegramChannel(TOKEN, CHAT_ID)
    assert channel.is_authorized(CHAT_ID)
    assert channel.is_authorized(int(CHAT_ID))  # Telegram sends ints
    assert not channel.is_authorized("999999")


def test_telegram_with_no_chat_id_authorizes_nobody():
    assert TelegramChannel(TOKEN, None).is_authorized("anything") is False


@pytest.mark.parametrize(
    "update",
    [
        {"update_id": 1},  # no message at all
        {"update_id": 2, "message": {"chat": {"id": 5}}},  # no text (photo, sticker)
        {"update_id": 3, "message": {"text": "hi"}},  # no chat
    ],
)
def test_extract_message_ignores_non_text_updates(update):
    assert extract_message(update) is None


def test_extract_message_reads_text_and_edits():
    assert extract_message({"message": {"text": "yes 1", "chat": {"id": 7}}}) == ("7", "yes 1")
    assert extract_message({"edited_message": {"text": "no", "chat": {"id": 7}}}) == ("7", "no")


# -- listener -------------------------------------------------------------


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "test.db"))


class StubChannel(TelegramChannel):
    """Telegram channel with the network replaced by scripted updates."""

    def __init__(self, updates_batches):
        super().__init__(TOKEN, CHAT_ID)
        self._batches = list(updates_batches)
        self.sent: list[str] = []

    def fetch_updates(self, offset, long_poll_seconds=25):
        self.last_offset = offset
        return self._batches.pop(0) if self._batches else []

    def send(self, text: str) -> str:
        self.sent.append(text)
        return "sent"


def make_listener(storage, channel):
    handler = ApprovalHandler(storage, channel, spawn=lambda fn: fn())
    return TelegramListener(storage, channel, handler)


def test_listener_approves_a_fix_from_a_message(storage):
    storage.create_incident("disk full", proposed_fix="echo fixed-it")
    channel = StubChannel([[{"update_id": 10, "message": {"text": "yes 1", "chat": {"id": int(CHAT_ID)}}}]])
    listener = make_listener(storage, channel)

    listener.poll_once()

    assert storage.get_incident(1).status == "resolved"
    assert any("running the fix" in s.lower() for s in channel.sent)
    assert any("fixed-it" in s for s in channel.sent)


def test_listener_ignores_messages_from_other_chats(storage):
    storage.create_incident("disk full", proposed_fix="echo nope")
    channel = StubChannel([[{"update_id": 10, "message": {"text": "yes 1", "chat": {"id": 999999}}}]])
    listener = make_listener(storage, channel)

    listener.poll_once()

    assert storage.get_incident(1).status == "open"
    assert channel.sent == []


def test_listener_advances_offset_past_processed_updates(storage):
    channel = StubChannel(
        [
            [{"update_id": 41, "message": {"text": "status", "chat": {"id": int(CHAT_ID)}}}],
            [],
        ]
    )
    listener = make_listener(storage, channel)

    listener.poll_once()
    listener.poll_once()

    # Second poll must ask for updates after the one already handled.
    assert channel.last_offset == 42


def test_listener_advances_offset_past_ignored_updates(storage):
    """An update we skip must still advance the offset, or it replays forever."""
    channel = StubChannel([[{"update_id": 77}], []])
    listener = make_listener(storage, channel)

    listener.poll_once()
    listener.poll_once()

    assert channel.last_offset == 78
