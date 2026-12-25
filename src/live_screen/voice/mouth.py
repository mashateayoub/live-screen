"""Speak sentences as they arrive, and fall silent at once when asked."""

import re
import subprocess
import threading
from collections import deque
from collections.abc import Callable
from typing import Protocol

END = re.compile(r"[.!?…][\"”’')\]]*(?=\s)|\n")
CLAUSE = re.compile(r"[,;:—](?=\s)")
LONG = 100  # characters: past this, a comma is a good enough place to start speaking


class Sentences:
    """Splits text that arrives in pieces into sentences worth saying."""

    def __init__(self):
        self._text = ""

    def add(self, text: str) -> list[str]:
        self._text += text
        done = []
        while end := self._break():
            done.append(speakable(self._text[:end]))
            self._text = self._text[end:]
        return [s for s in done if s]

    def _break(self) -> int | None:
        if found := END.search(self._text):
            if found.end() <= LONG * 1.5:
                return found.end()
        if len(self._text) > LONG and (clause := CLAUSE.search(self._text, LONG // 2)):
            return clause.end()
        return found.end() if found else None

    def flush(self) -> list[str]:
        rest, self._text = speakable(self._text), ""
        return [rest] if rest else []


def speakable(text: str) -> str:
    """Drop Markdown, and anything with no words in it."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*`#]+", "", text).replace("_", " ")
    text = " ".join(text.split())
    return text if re.search(r"\w", text) else ""


class Player(Protocol):
    def start(self, clip) -> None:
        """Begin playing, without waiting."""

    def wait(self) -> None:
        """Return when the clip has finished or was stopped."""

    def stop(self) -> None: ...


class Mouth:
    """Prepares the next sentence while the current one plays."""

    def __init__(self, synthesize: Callable, player: Player):
        self._synthesize = synthesize
        self._player = player
        self._cond = threading.Condition()
        self._texts: deque[str] = deque()
        self._clips: deque = deque()
        self._pending = 0  # sentences not yet finished
        self._generation = 0  # goes up on stop(), so work begun before it is thrown away
        self._held = False
        for work in (self._prepare, self._play):
            threading.Thread(target=work, daemon=True).start()

    @property
    def speaking(self) -> bool:
        with self._cond:
            return self._pending > 0

    def say(self, text: str) -> None:
        with self._cond:
            self._texts.append(text)
            self._pending += 1
            self._cond.notify_all()

    def stop(self) -> None:
        with self._cond:
            self._generation += 1
            self._texts.clear()
            self._clips.clear()
            self._pending = 0
            self._player.stop()

    def hold(self) -> None:
        """Start nothing new until release()."""
        with self._cond:
            self._held = True

    def release(self) -> None:
        with self._cond:
            self._held = False
            self._cond.notify_all()

    def _prepare(self) -> None:
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._texts)
                text, generation = self._texts.popleft(), self._generation
            try:
                clip = self._synthesize(text)
            except Exception as error:  # one odd sentence must not end all speech
                print(f"Could not say {text!r}: {error}")
                clip = None
            with self._cond:
                if generation != self._generation:
                    continue
                if clip is None:
                    self._pending -= 1
                else:
                    self._clips.append(clip)
                self._cond.notify_all()

    def _play(self) -> None:
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._clips and not self._held)
                generation = self._generation
                self._player.start(self._clips.popleft())  # under the lock, so stop() sees it
            self._player.wait()
            with self._cond:
                if generation == self._generation:
                    self._pending -= 1


class Speaker:
    """Plays clips on the default output, or a named PulseAudio/PipeWire sink."""

    def __init__(self, rate: int = 24000, device: str | None = None):
        self._command = [
            "pacat", "--raw", f"--rate={rate}", "--channels=1", "--format=float32le",
            "--latency-msec=60", "--client-name=live-screen",
        ]  # fmt: skip
        if device:
            self._command.append(f"--device={device}")
        self._process: subprocess.Popen | None = None
        self._data = b""

    def start(self, clip) -> None:
        self._data = clip.astype("float32").tobytes()
        self._process = subprocess.Popen(self._command, stdin=subprocess.PIPE)

    def wait(self) -> None:
        self._process.communicate(self._data)

    def stop(self) -> None:
        if self._process:
            self._process.kill()  # drops what is still buffered too


class Voice:
    """Kokoro, on the CPU."""

    def __init__(self, model: str, voices: str, name: str = "af_heart"):
        from kokoro_onnx import Kokoro

        self._kokoro = Kokoro(model, voices)
        self._name = name
        self("Ready.")  # the first run is slow; get it over with

    def __call__(self, text: str):
        return self._kokoro.create(text, voice=self._name)[0]
