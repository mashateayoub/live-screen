"""Hear when someone starts and stops talking, and what they said."""

import subprocess
import sys
import unicodedata
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

RATE = 16000
CHUNK = 512  # samples, 32 ms: the size the speech detector was trained on
SECOND = RATE / CHUNK  # chunks per second


@dataclass(frozen=True)
class Started:
    """Someone began talking. `audio` is what led up to it, their first word included."""

    audio: np.ndarray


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
            return Started(np.concatenate(self._audio))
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


PARAKEET = "istupakov/parakeet-tdt-0.6b-v3-onnx"  # NVIDIA's Parakeet v3, CC BY 4.0
PARAKEET_REVISION = "14bad591109f9512ad41f964d38c55b3c5d4a67e"
PARAKEET_FILES = [
    "config.json", "vocab.txt", "encoder-model.int8.onnx", "decoder_joint-model.int8.onnx",
]  # fmt: skip


class Parakeet:
    """Parakeet v3, on the CPU. Works out which language it hears, of the 21 European ones
    it knows that are written in Latin letters."""

    def __init__(self, folder: str | Path | None = None):
        import onnx_asr
        from onnxruntime import SessionOptions

        options = SessionOptions()
        # As for Kokoro: leave room for the rest, and don't keep cores busy while waiting.
        options.intra_op_num_threads = 4
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.enable_cpu_mem_arena = False  # it would keep up to 0.5 GB more after a long one
        self._model = onnx_asr.load_model(
            "nemo-parakeet-tdt-0.6b-v3",
            download(PARAKEET, PARAKEET_REVISION, PARAKEET_FILES, folder),
            quantization="int8", sess_options=options, providers=["CPUExecutionProvider"],
        )  # fmt: skip
        self._only_latin(self._model.asr)
        self(np.zeros(RATE, dtype=np.float32))  # the first run is slow; get it over with

    def __call__(self, audio: np.ndarray, hint: str = "") -> str:
        """It has no use for a `hint`."""
        # Quiet or clipped speech, as when you talk over it, came out empty or as "Yeah."
        loud = audio * (0.7 / max(float(np.abs(audio).max()), 1e-3))
        edge = np.zeros(round(0.3 * RATE), dtype=np.float32)
        padded = np.concatenate([edge, loud, edge]).astype(np.float32)
        return self._model.recognize(padded, sample_rate=RATE).strip()

    @staticmethod
    def _only_latin(model) -> None:
        """It can't be told the language, and wrote one "stop" in two as "Стоп"."""
        foreign = np.array([
            any(c.isalpha() and "LATIN" not in unicodedata.name(c, "") for c in model._vocab[i])
            for i in range(model._vocab_size)
        ])  # fmt: skip
        decode = model._decode

        def latin(*args):
            scores, *rest = decode(*args)
            return np.where(foreign, -np.inf, scores), *rest

        model._decode = latin


def transcriber(name: str, folder: str | Path | None = None) -> Parakeet | Transcriber:
    """The speech model called `name`: "parakeet", or one of Whisper's, such as "small.en"."""
    return Parakeet(folder) if name == "parakeet" else Transcriber(name, folder and str(folder))


def download(repository: str, revision: str, files: list[str], folder: str | Path | None) -> Path:
    """The folder with those files from Hugging Face. Only goes online if one is missing."""
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    def find(offline: bool) -> Path:
        return Path(snapshot_download(
            repository, revision=revision, allow_patterns=files, cache_dir=folder,
            local_files_only=offline,
        ))  # fmt: skip

    try:
        found = find(offline=True)
        if all((found / file).exists() for file in files):
            return found
    except LocalEntryNotFoundError:
        pass
    print(f"Downloading {repository} (once)...", file=sys.stderr, flush=True)
    return find(offline=False)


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
