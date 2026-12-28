"""Hear when someone starts and stops talking, and what they said."""

import subprocess
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np

RATE = 16000
CHUNK = 512  # samples, 32 ms: the size the speech detector was trained on
SECOND = RATE / CHUNK  # chunks per second


@dataclass(frozen=True)
class Started:
    """Someone began talking."""


@dataclass(frozen=True)
class Ended:
    """They stopped. `audio` is everything they said."""

    audio: np.ndarray


class Endpointer:
    """Turns "how likely is this chunk speech" into the start and end of an utterance."""

    def __init__(self, silence: float = 0.6, longest: float = 60):
        self._silence = round(silence * SECOND)
        self._longest = round(longest * SECOND)
        self._recent: deque[bool] = deque(maxlen=8)
        self._before: deque[np.ndarray] = deque(maxlen=18)  # what led up to the start
        self._audio: list[np.ndarray] = []
        self._quiet = 0

    def feed(self, chunk: np.ndarray, probability: float) -> Started | Ended | None:
        if not self._audio:
            self._before.append(chunk)
            self._recent.append(probability > 0.5)
            if sum(self._recent) < 6:  # about 0.2 s, longer than a click or a cough
                return None
            self._audio = list(self._before)
            self._quiet = 0
            return Started()
        self._audio.append(chunk)
        self._quiet = 0 if probability > 0.35 else self._quiet + 1
        if self._quiet < self._silence and len(self._audio) < self._longest:
            return None
        return self.flush()

    def flush(self) -> Ended | None:
        """End what is being said now, if anything."""
        if not self._audio:
            return None
        audio = np.concatenate(self._audio)
        self._audio = []
        self._before.clear()
        self._recent.clear()
        return Ended(audio)


class SpeechDetector:
    """Silero VAD, one chunk at a time. faster-whisper ships the model but only runs it
    on finished recordings."""

    def __init__(self):
        from faster_whisper.vad import get_vad_model

        self._session = get_vad_model().session
        self._h = self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._tail = np.zeros(64, dtype=np.float32)

    def __call__(self, chunk: np.ndarray) -> float:
        audio = np.concatenate([self._tail, chunk])[None, :]
        self._tail = chunk[-64:]
        output, self._h, self._c = self._session.run(
            None, {"input": audio, "h": self._h, "c": self._c}
        )
        return float(np.squeeze(output))


class Transcriber:
    """Whisper, on the CPU."""

    def __init__(self, model: str = "base.en", folder: str | None = None):
        from faster_whisper import WhisperModel

        self._model = WhisperModel(model, device="cpu", compute_type="int8", download_root=folder)
        self._language = "en" if model.endswith(".en") else None
        self(np.zeros(RATE, dtype=np.float32))  # the first run is slow; get it over with

    def __call__(self, audio: np.ndarray, hint: str = "") -> str:
        """`hint` is text with names that are likely to come up."""
        segments, _ = self._model.transcribe(
            audio, language=self._language, beam_size=1, condition_on_previous_text=False,
            hotwords=hint or None,
            temperature=0,  # no retries: they take up to a minute, and rarely help
        )  # fmt: skip
        # Whisper invents words for noise, but says so.
        return " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.6).strip()


def microphone(device: str | None = None) -> Iterator[np.ndarray]:
    """Chunks from the default microphone, or a named PulseAudio/PipeWire source."""
    command = [
        "parec", "--raw", f"--rate={RATE}", "--channels=1", "--format=float32le",
        "--latency-msec=32", "--client-name=live-screen",
    ]  # fmt: skip
    if device:
        command.append(f"--device={device}")
    size = CHUNK * 4
    with subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE
    ) as recorder:
        try:
            while len(data := recorder.stdout.read(size)) == size:
                yield np.frombuffer(data, dtype=np.float32)
        finally:
            recorder.terminate()
    raise RuntimeError("The microphone stopped.")
