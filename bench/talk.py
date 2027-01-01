"""Hold a real spoken conversation with live-screen-talk, and time it by listening.

    uv run --extra voice python bench/talk.py     # uses your Codex plan

A synthetic voice plays the user. Sound goes through two temporary virtual audio
devices and the screen is virtual, so your microphone, speakers and desktop are not
used. Needs Xvfb, PulseAudio or PipeWire, and the system python3 with GTK.
"""

import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
from run import start_xvfb

from live_screen.voice.ears import transcriber
from live_screen.voice.mouth import Speaker, Voice
from live_screen.voice.talk import CACHE, fetch, hearing

ROOT = Path(__file__).resolve().parent.parent
RATE = 16000
QUESTIONS = [
    "What does the small window on the screen ask me to do?",
    "How many buttons do you see in that window?",
    "Is there a web browser open right now?",
    "What is written on the button?",
    "What color is the background behind the window?",
]


def pactl(*args: str) -> str:
    return subprocess.run(["pactl", *args], check=True, capture_output=True, text=True).stdout.strip()


class Recorder:
    """Everything played on a sink, with the time it was heard."""

    def __init__(self, sink: str):
        self._process = subprocess.Popen(
            ["parec", "--raw", f"--rate={RATE}", "--channels=1", "--format=float32le",
             "--latency-msec=20", f"--device={sink}.monitor"],
            stdout=subprocess.PIPE,
        )  # fmt: skip
        self._blocks: list[tuple[float, np.ndarray]] = []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        while data := self._process.stdout.read(320 * 4):  # 20 ms
            self._blocks.append((time.monotonic(), np.frombuffer(data, dtype=np.float32)))

    def loud(self, since: float) -> list[float]:
        return [t for t, b in list(self._blocks) if t > since and np.abs(b).max() > 0.01]

    def audio(self, since: float) -> np.ndarray:
        return np.concatenate([b for t, b in list(self._blocks) if t > since])

    def first(self, since: float, timeout: float = 45) -> float:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if found := self.loud(since):
                return found[0]
            time.sleep(0.02)
        sys.exit("No reply was heard.")

    def wait_for_quiet(self, seconds: float = 3) -> None:
        while self.loud(time.monotonic() - seconds):
            time.sleep(0.1)

    def close(self) -> None:
        self._process.terminate()


def trim(clip: np.ndarray) -> np.ndarray:
    """Without silence at the ends, so the times are from when speech really stops."""
    loud = np.flatnonzero(np.abs(clip) > 0.01)
    return clip[loud[0] : loud[-1] + 1]


def main() -> None:
    voice = Voice(fetch("kokoro-v1.0.onnx"), fetch("voices-v1.0.bin"), "am_michael")
    transcribe = transcriber(hearing(), CACHE)  # the one it uses, so that it is downloaded by then
    modules, processes = [], []
    folder = tempfile.TemporaryDirectory()
    sent = Path(folder.name) / "sent"
    try:
        for name in ("live_screen_bench_mic", "live_screen_bench_out"):
            modules.append(pactl("load-module", "module-null-sink", f"sink_name={name}"))
        mic = Speaker(device="live_screen_bench_mic")
        xvfb, display = start_xvfb()
        processes.append(xvfb)
        env = os.environ | {"DISPLAY": display, "NO_AT_BRIDGE": "1"}
        window = subprocess.Popen(
            ["/usr/bin/python3", str(ROOT / "bench/window.py"), str(sent)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )  # fmt: skip
        processes.append(window)
        window.stdout.readline()
        talk = subprocess.Popen(
            [sys.executable, "-u", "-m", "live_screen.voice.talk", "--control",
             "--model", "gpt-6.2-sol",
             "--microphone", "live_screen_bench_mic.monitor", "--speaker", "live_screen_bench_out"],
            env=env, stdout=subprocess.PIPE, text=True,
        )  # fmt: skip
        processes.append(talk)
        ready = threading.Event()

        def echo() -> None:
            for line in talk.stdout:
                print("   |", line, end="", flush=True)
                if line.startswith("Listening"):
                    ready.set()

        threading.Thread(target=echo, daemon=True).start()
        if not ready.wait(120):
            sys.exit("live-screen-talk did not start")
        out = Recorder("live_screen_bench_out")
        time.sleep(1)

        def tell(text: str) -> tuple[float, float]:
            clip = trim(voice(text))
            began = time.monotonic()
            mic.start(clip)
            mic.wait()  # returns once it has all been played
            return began, time.monotonic()

        delays = []
        for question in QUESTIONS:
            _, ended = tell(question)
            delays.append(out.first(ended) - ended)
            out.wait_for_quiet()
            print(f"{question} -> {delays[-1]:.2f} s: {transcribe(out.audio(ended))}")
        print(f"reply heard after: median {statistics.median(delays):.2f} s, slowest {max(delays):.2f} s")

        silences = []
        clips = [trim(voice(words)) for words in ("Stop.", "Never mind.", "Okay, stop talking.")]
        for clip in clips * 2:
            _, ended = tell("Please tell me a long story about a sailor, in ten sentences.")
            out.first(ended)
            time.sleep(1.5)
            while not out.loud(time.monotonic() - 0.06):  # not in a pause between words
                time.sleep(0.005)
            began = time.monotonic()
            mic.start(clip)
            mic.wait()
            time.sleep(4)
            silences.append(max(out.loud(began), default=began) - began)
        print(f"silent after being interrupted: {', '.join(f'{s:.2f}' for s in silences)} s")

        _, began = tell("Click the text field, type the word hello, then click the send button.")
        out.first(began)
        out.wait_for_quiet(6)
        if not sent.exists():
            tell("Yes, go ahead.")  # it is told to check before sending things
        while time.monotonic() < began + 90 and not sent.exists():
            time.sleep(0.05)
        text = sent.read_text() if sent.exists() else None
        print(f"window received {text!r} after {time.monotonic() - began:.1f} s")
        out.wait_for_quiet()
        out.close()
    finally:
        for process in reversed(processes):
            process.terminate()
            process.wait()
        for module in modules:
            pactl("unload-module", module)
        folder.cleanup()


if __name__ == "__main__":
    main()
