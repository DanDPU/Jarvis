"""Text-to-speech, with a swappable engine.

- pyttsx3 (default): offline, free, robotic.
- elevenlabs: needs an API key and internet, but this is the cinematic voice --
  pick a British one and it sounds like the films.

Audio fetching is kept separate from playback so the network path can be tested
without a sound card.
"""
from __future__ import annotations

import logging

logger = logging.getLogger("jarvis.voice.tts")

ELEVENLABS_API = "https://api.elevenlabs.io/v1/text-to-speech"
# Raw PCM avoids needing an mp3 decoder; sounddevice can play these bytes directly.
PCM_SAMPLE_RATE = 24000


class Pyttsx3Engine:
    name = "pyttsx3"

    def speak(self, text: str) -> None:
        import pyttsx3

        engine = pyttsx3.init()
        engine.say(text)
        engine.runAndWait()


class ElevenLabsEngine:
    name = "elevenlabs"

    def __init__(self, api_key: str | None, voice_id: str, model: str = "eleven_turbo_v2_5"):
        self.api_key = api_key
        self.voice_id = voice_id
        self.model = model

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.voice_id)

    def synthesize(self, text: str) -> bytes:
        """Fetch raw PCM audio for `text`. Raises on API failure."""
        import requests

        response = requests.post(
            f"{ELEVENLABS_API}/{self.voice_id}",
            params={"output_format": f"pcm_{PCM_SAMPLE_RATE}"},
            headers={"xi-api-key": self.api_key, "Content-Type": "application/json"},
            json={"text": text, "model_id": self.model},
            timeout=30,
        )
        response.raise_for_status()
        return response.content

    def play(self, audio: bytes) -> None:
        import sounddevice as sd

        # RawOutputStream takes bytes directly, so numpy isn't needed.
        stream = sd.RawOutputStream(samplerate=PCM_SAMPLE_RATE, channels=1, dtype="int16")
        with stream:
            stream.write(audio)

    def speak(self, text: str) -> None:
        self.play(self.synthesize(text))


class FallbackEngine:
    """Try the preferred engine; drop to the offline one if it fails.

    A voice assistant that goes mute because an API is down or a quota ran out is
    worse than one that sounds robotic for a day.
    """

    name = "fallback"

    def __init__(self, primary, backup):
        self.primary = primary
        self.backup = backup

    def speak(self, text: str) -> None:
        try:
            self.primary.speak(text)
            return
        except Exception as exc:  # noqa: BLE001
            logger.warning("%s TTS failed (%s); falling back to %s.", self.primary.name, exc, self.backup.name)
        self.backup.speak(text)


def build_engine(config):
    """Pick a TTS engine from config."""
    choice = (config.tts_engine or "pyttsx3").lower()
    if choice == "elevenlabs":
        eleven = ElevenLabsEngine(config.elevenlabs_api_key, config.elevenlabs_voice_id)
        if not eleven.configured:
            logger.warning(
                "TTS_ENGINE=elevenlabs but ELEVENLABS_API_KEY/VOICE_ID are missing; using pyttsx3."
            )
            return Pyttsx3Engine()
        return FallbackEngine(eleven, Pyttsx3Engine())
    if choice != "pyttsx3":
        raise RuntimeError(f"Invalid TTS_ENGINE '{choice}'; expected pyttsx3 or elevenlabs.")
    return Pyttsx3Engine()


def speak(text: str, engine=None) -> None:
    """Speak `text`. Without an engine, uses the offline default."""
    (engine or Pyttsx3Engine()).speak(text)
