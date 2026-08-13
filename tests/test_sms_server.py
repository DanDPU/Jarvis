"""Twilio webhook layer: request authentication and response shape.

The command logic itself is channel-neutral and covered in test_approvals.py.
"""
import pytest

from jarvis.channels.twilio_channel import TwilioChannel
from jarvis.config import Config
from jarvis.sms_server import create_app
from jarvis.storage import Storage

USER_NUMBER = "+15551230000"
STRANGER_NUMBER = "+15559998888"
PUBLIC_URL = "https://jarvis.example.com/sms"


@pytest.fixture
def config(tmp_path):
    return Config(
        anthropic_api_key="fake-key",
        db_path=str(tmp_path / "test.db"),
        user_phone_number=USER_NUMBER,
        twilio_auth_token="secret-token",
        sms_webhook_public_url=PUBLIC_URL,
    )


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "test.db"))


def make_app(config, storage):
    channel = TwilioChannel("sid", config.twilio_auth_token, "+15550000000", USER_NUMBER)
    return create_app(config, storage, channel)


def sign(params, url=PUBLIC_URL, token="secret-token"):
    from twilio.request_validator import RequestValidator

    return RequestValidator(token).compute_signature(url, params)


def test_rejects_unsigned_request(config, storage):
    client = make_app(config, storage).test_client()
    resp = client.post("/sms", data={"From": USER_NUMBER, "Body": "yes 1"})
    assert resp.status_code == 403


def test_fails_closed_without_public_url(config, storage):
    config.sms_webhook_public_url = None
    client = make_app(config, storage).test_client()
    resp = client.post(
        "/sms",
        data={"From": USER_NUMBER, "Body": "status"},
        headers={"X-Twilio-Signature": "anything"},
    )
    assert resp.status_code == 403


def test_rejects_signature_for_a_different_url(config, storage):
    """A signature valid for another URL must not be accepted here."""
    params = {"From": USER_NUMBER, "Body": "status"}
    bad = sign(params, url="https://attacker.example.com/sms")
    client = make_app(config, storage).test_client()
    resp = client.post("/sms", data=params, headers={"X-Twilio-Signature": bad})
    assert resp.status_code == 403


def test_accepts_correctly_signed_request(config, storage):
    params = {"From": USER_NUMBER, "Body": "status"}
    client = make_app(config, storage).test_client()
    resp = client.post("/sms", data=params, headers={"X-Twilio-Signature": sign(params)})

    assert resp.status_code == 200
    assert b"No open incidents" in resp.data


def test_signed_request_from_stranger_gets_empty_response(config, storage):
    params = {"From": STRANGER_NUMBER, "Body": "yes 1"}
    client = make_app(config, storage).test_client()
    resp = client.post("/sms", data=params, headers={"X-Twilio-Signature": sign(params)})

    assert resp.status_code == 200
    assert b"<Message>" not in resp.data


def test_allow_unsigned_escape_hatch(config, storage):
    config.sms_allow_unsigned = True
    client = make_app(config, storage).test_client()
    resp = client.post("/sms", data={"From": USER_NUMBER, "Body": "status"})
    assert resp.status_code == 200


def test_health_endpoint(config, storage):
    resp = make_app(config, storage).test_client().get("/health")
    assert resp.status_code == 200
