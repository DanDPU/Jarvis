"""Shared microphone input and Vosk recognizer plumbing."""
from __future__ import annotations

import json
import queue
from typing import Iterator, Optional


class MicrophoneStream:
    """Wraps sounddevice + vosk to yield recognized text as speech is heard.

    Requires the optional `sounddevice` and `vosk` packages, and a downloaded
    Vosk model (see README for setup). Import is deferred so the rest of
    Jarvis works without these installed.
    """

    def __init__(self, model_path: str, sample_rate: int = 16000):
        import sounddevice as sd
        from vosk import KaldiRecognizer, Model

        self.sample_rate = sample_rate
        self._model = Model(model_path)
        self._recognizer = KaldiRecognizer(self._model, sample_rate)
        self._queue: queue.Queue[bytes] = queue.Queue()
        self._stream = sd.RawInputStream(
            samplerate=sample_rate,
            blocksize=8000,
            dtype="int16",
            channels=1,
            callback=self._callback,
        )

    def _callback(self, indata, frames, time_info, status) -> None:  # noqa: ANN001
        self._queue.put(bytes(indata))

    def __enter__(self) -> "MicrophoneStream":
        self._stream.start()
        return self

    def __exit__(self, *exc) -> None:  # noqa: ANN002
        self._stream.stop()
        self._stream.close()

    def listen(self) -> Iterator[str]:
        """Yield final recognized utterances as they complete."""
        while True:
            data = self._queue.get()
            if self._recognizer.AcceptWaveform(data):
                result = json.loads(self._recognizer.Result())
                text = result.get("text", "").strip()
                if text:
                    yield text

    def listen_once(self, timeout_seconds: float = 8.0) -> Optional[str]:
        """Block until one final utterance is recognized or timeout elapses."""
        import time

        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            try:
                data = self._queue.get(timeout=max(0.1, deadline - time.time()))
            except queue.Empty:
                break
            if self._recognizer.AcceptWaveform(data):
                result = json.loads(self._recognizer.Result())
                text = result.get("text", "").strip()
                if text:
                    return text
        return None
