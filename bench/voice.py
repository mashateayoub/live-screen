"""Time open-source speech-to-text and speech output on this CPU.

    uv run --extra voice python bench/voice.py

Kokoro speaks the test sentences and Whisper transcribes them back, so no microphone
is used and nothing leaves the machine after the first model download. A synthetic
voice is easier to understand than a person, so treat the error rate as a floor.
"""

import argparse
import re
import statistics
import time
import urllib.request
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel
from kokoro_onnx import Kokoro

CACHE = Path.home() / ".cache" / "live-screen" / "voice"
RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1"
VOICES = "voices-v1.0.bin"
SENTENCES = [
    "What is open on my second monitor?",
    "Click the send button and tell me what happens.",
    "Open the browser and search for the weather in Casablanca.",
    "Can you read the error message in the terminal?",
    "Scroll down until you find the pricing table.",
    "Ask Codex to fix the failing test and run it again.",
    "Stop, that is the wrong window.",
    "Switch back to the editor and save the file.",
]


def fetch(name: str) -> str:
    path = CACHE / name
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        print(f"downloading {name}...")
        part = path.with_suffix(".part")
        urllib.request.urlretrieve(f"{RELEASE}/{name}", part)
        part.rename(path)
    return str(path)


def words(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).split()


def mistakes(said: str, heard: str) -> int:
    """Words to insert, drop or change to turn what was heard into what was said."""
    a, b = words(said), words(heard)
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[-1]


def to_16k(samples: np.ndarray, rate: int) -> np.ndarray:
    positions = np.arange(0, len(samples), rate / 16000)
    return np.interp(positions, np.arange(len(samples)), samples).astype(np.float32)


def noisy(samples: np.ndarray, decibels: float) -> np.ndarray:
    """Add white noise that many decibels below the speech, the same on every run."""
    noise = np.random.default_rng(0).standard_normal(len(samples))
    level = np.sqrt(np.mean(samples**2) / 10 ** (decibels / 10))
    return (samples + noise * level).astype(np.float32)


def speak(model_file: str) -> list[np.ndarray]:
    kokoro = Kokoro(fetch(model_file), fetch(VOICES))
    kokoro.create("Warm up.", voice="af_heart")
    clips, times, speeds = [], [], []
    for sentence in SENTENCES:
        began = time.perf_counter()
        samples, rate = kokoro.create(sentence, voice="af_heart")
        times.append(time.perf_counter() - began)
        speeds.append(times[-1] / (len(samples) / rate))
        clips.append(to_16k(samples, rate))
    print(
        f"| {model_file} | {statistics.median(times):.2f} | {max(times):.2f} "
        f"| {statistics.median(speeds):.2f} |"
    )
    return clips


def listen(size: str, clips: list[np.ndarray]) -> None:
    model = WhisperModel(size, device="cpu", compute_type="int8", download_root=str(CACHE))

    def transcribe(audio: np.ndarray) -> str:
        segments, _ = model.transcribe(audio, language="en", beam_size=1)
        return " ".join(s.text for s in segments)  # the work happens while iterating

    transcribe(clips[0])  # warm up
    total = sum(len(words(s)) for s in SENTENCES)
    times, errors = [], []
    for version in (clips, [noisy(c, 10) for c in clips]):
        wrong = 0
        for sentence, clip in zip(SENTENCES, version):
            began = time.perf_counter()
            heard = transcribe(clip)
            times.append(time.perf_counter() - began)
            wrong += mistakes(sentence, heard)
        errors.append(f"{100 * wrong / total:.0f}%")
    print(
        f"| {size} | {statistics.median(times):.2f} | {max(times):.2f} "
        f"| {errors[0]} | {errors[1]} |"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen", nargs="+", default=["tiny.en", "base.en", "small.en"])
    args = parser.parse_args()

    print("\n| Kokoro model | median s per sentence | slowest | s of work per s of speech |")
    print("| --- | --- | --- | --- |")
    speak("kokoro-v1.0.int8.onnx")
    clips = speak("kokoro-v1.0.onnx")
    print("\n| Whisper model | median s | slowest | words wrong, clean | with noise |")
    print("| --- | --- | --- | --- | --- |")
    for size in args.listen:
        listen(size, clips)


if __name__ == "__main__":
    main()
