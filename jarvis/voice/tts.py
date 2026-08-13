"""Text-to-speech output using pyttsx3 (offline)."""
from __future__ import annotations


def speak(text: str) -> None:
    import pyttsx3

    engine = pyttsx3.init()
    engine.say(text)
    engine.runAndWait()
