import pytest

from jarvis.config import Config
from jarvis.voice.tts import (
    ElevenLabsEngine,
    FallbackEngine,
    Pyttsx3Engine,
    build_engine,
)


class FakeResponse:
    def __init__(self, content=b"audio-bytes", status=200):
        self.content = content
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"status {self.status_code}")


def test_build_engine_defaults_to_offline():
    assert isinstance(build_engine(Config()), Pyttsx3Engine)


def test_build_engine_rejects_unknown_engine():
    with pytest.raises(RuntimeError, match="Invalid TTS_ENGINE"):
        build_engine(Config(tts_engine="singing-telegram"))


def test_elevenlabs_without_credentials_falls_back_to_offline():
    engine = build_engine(Config(tts_engine="elevenlabs"))
    assert isinstance(engine, Pyttsx3Engine)


def test_elevenlabs_configured_wraps_offline_as_backup():
    engine = build_engine(
        Config(tts_engine="elevenlabs", elevenlabs_api_key="key", elevenlabs_voice_id="voice")
    )
    assert isinstance(engine, FallbackEngine)
    assert isinstance(engine.primary, ElevenLabsEngine)
    assert isinstance(engine.backup, Pyttsx3Engine)


def test_synthesize_calls_the_api_correctly(monkeypatch):
    engine = ElevenLabsEngine("secret-key", "voice-123")
    captured = {}

    def fake_post(url, params, headers, json, timeout):
        captured.update(url=url, params=params, headers=headers, json=json)
        return FakeResponse()

    monkeypatch.setattr("requests.post", fake_post)
    audio = engine.synthesize("hello there")

    assert audio == b"audio-bytes"
    assert captured["url"].endswith("/voice-123")
    assert captured["headers"]["xi-api-key"] == "secret-key"
    assert captured["json"]["text"] == "hello there"
    assert captured["params"]["output_format"].startswith("pcm_")


def test_fallback_uses_backup_when_primary_fails():
    class Boom:
        name = "boom"

        def speak(self, text):
            raise RuntimeError("api down")

    class Backup:
        name = "backup"

        def __init__(self):
            self.spoken = []

        def speak(self, text):
            self.spoken.append(text)

    backup = Backup()
    FallbackEngine(Boom(), backup).speak("still say this")
    assert backup.spoken == ["still say this"]


def test_fallback_does_not_use_backup_when_primary_works():
    class Primary:
        name = "primary"

        def __init__(self):
            self.spoken = []

        def speak(self, text):
            self.spoken.append(text)

    class Backup:
        name = "backup"

        def speak(self, text):
            raise AssertionError("backup should not be used")

    primary = Primary()
    FallbackEngine(primary, Backup()).speak("hello")
    assert primary.spoken == ["hello"]
