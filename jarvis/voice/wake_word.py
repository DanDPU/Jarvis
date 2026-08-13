"""Wake word detection ("Ok Jarvis") built on continuous Vosk transcription."""
from __future__ import annotations

from jarvis.voice.audio import MicrophoneStream


def wait_for_wake_word(mic: MicrophoneStream, wake_word: str) -> None:
    """Block until an utterance containing the wake word is heard."""
    wake_word = wake_word.lower()
    for text in mic.listen():
        if wake_word in text.lower():
            return
