"""Voice interaction loop: "Ok Jarvis" -> listen -> agent -> speak."""
from __future__ import annotations

import logging

from jarvis.agent import JarvisAgent
from jarvis.config import Config
from jarvis.voice.audio import MicrophoneStream
from jarvis.voice.tts import speak
from jarvis.voice.wake_word import wait_for_wake_word

logger = logging.getLogger("jarvis.voice")


def run_voice_loop(config: Config, agent: JarvisAgent) -> None:
    if not config.vosk_model_path:
        raise RuntimeError(
            "VOSK_MODEL_PATH is not set. Download a model from "
            "https://alphacephei.com/vosk/models and point VOSK_MODEL_PATH at it."
        )

    with MicrophoneStream(config.vosk_model_path) as mic:
        logger.info("Listening for wake word '%s'...", config.wake_word)
        while True:
            wait_for_wake_word(mic, config.wake_word)
            speak("Yes?")
            command = mic.listen_once(timeout_seconds=8.0)
            if not command:
                speak("I didn't catch that.")
                continue
            logger.info("Heard command: %s", command)
            reply = agent.send(command)
            print(f"Jarvis: {reply}")
            speak(reply)
