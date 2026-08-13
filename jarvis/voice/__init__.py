"""Voice interface: wake word detection, speech-to-text, and text-to-speech.

Runs fully offline using Vosk (STT/wake word) and pyttsx3 (TTS). These are
optional dependencies (see requirements-voice.txt) since they need a
microphone/speaker and are only relevant when running Jarvis locally, not
in a headless/server context.
"""
