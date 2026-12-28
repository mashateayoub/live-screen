"""Speak sentences as they arrive, and fall silent at once when asked."""

import re
import subprocess
import sys
import threading
import time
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

    def stop(self):
        """Fall silent. Returns the part of the clip that was not heard yet, or None."""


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
        self._playing = ""  # the sentence being played
        self._paused = False  # it was cut short, and its rest is first in line
        self._said: deque[list] = deque(maxlen=8)  # [sentence, when it ended or None]
        for work in (self._prepare, self._play):
            threading.Thread(target=work, daemon=True).start()

    @property
    def speaking(self) -> bool:
        """Is something playing, or about to? Not while held."""
        with self._cond:
            return self._pending > 0 and not self._held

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
            self._paused = False
            self._player.stop()

    def hold(self) -> None:
        """Fall silent, but go on from there at release()."""
        with self._cond:
            self._held = True
            if self._playing and not self._paused:
                rest = self._player.stop()
                if rest is not None:
                    self._clips.appendleft((self._playing, rest))
                    self._paused = True

    def release(self) -> None:
        with self._cond:
            self._held = False
            self._cond.notify_all()

    def lately(self, seconds: float) -> list[str]:
        """The sentences that were playing at any time in the last so many seconds."""
        since = time.monotonic() - seconds
        with self._cond:
            return [text for text, ended in self._said if ended is None or ended >= since]

    def _prepare(self) -> None:
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._texts)
                text, generation = self._texts.popleft(), self._generation
            try:
                clip = self._synthesize(text)
            except Exception as error:  # one odd sentence must not end all speech
                print(f"Could not say {text!r}: {error}", file=sys.stderr)
                clip = None
            with self._cond:
                if generation != self._generation:
                    continue
                if clip is None:
                    self._pending -= 1
                else:
                    self._clips.append((text, clip))
                self._cond.notify_all()

    def _play(self) -> None:
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._clips and not self._held)
                generation = self._generation
                self._playing, clip = self._clips.popleft()
                self._said.append([self._playing, None])
                try:
                    self._player.start(clip)  # under the lock, so stop() sees it
                    problem = None
                except Exception as error:  # such as no memory: try again with the next
                    problem = error
            if problem:
                print(f"Could not play {self._playing!r}: {problem}", file=sys.stderr)
            else:
                self._player.wait()
            with self._cond:
                self._playing = ""
                self._said[-1][1] = time.monotonic()
                if self._paused:
                    self._paused = False
                elif generation == self._generation:
                    self._pending -= 1


REPEAT = 0.35  # seconds: pacat's own delay, and a little said twice rather than lost


class Speaker:
    """Plays clips on the default output, or a named PulseAudio/PipeWire sink."""

    def __init__(self, rate: int = 24000, device: str | None = None):
        self._command = [
            "pacat", "--raw", f"--rate={rate}", "--channels=1", "--format=float32le",
            "--latency-msec=60", "--client-name=live-screen",
        ]  # fmt: skip
        if device:
            self._command.append(f"--device={device}")
        self._rate = rate
        self._process: subprocess.Popen | None = None
        self._clip = None
        self._began = 0.0

    def start(self, clip) -> None:
        self._clip, self._began = clip, time.monotonic()
        self._process = subprocess.Popen(
            self._command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL
        )

    def wait(self) -> None:
        self._process.communicate(self._clip.astype("float32").tobytes())

    def stop(self):
        if not self._process:
            return None
        self._process.kill()  # drops what is still buffered too
        played = time.monotonic() - self._began - REPEAT
        rest = self._clip[max(0, int(played * self._rate)) :]
        return rest if len(rest) else None


class Voice:
    """Kokoro, on the CPU."""

    def __init__(self, model: str, voices: str, name: str = "af_heart"):
        import onnxruntime
        from kokoro_onnx import Kokoro

        # By default it takes every core and keeps them busy even while waiting. On a busy
        # computer it then speaks slower than real time, and you are not heard meanwhile.
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 4
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        session = onnxruntime.InferenceSession(
            model, options, providers=["CPUExecutionProvider"]
        )
        self._kokoro = Kokoro.from_session(session, voices)
        self._name = name
        self("Ready.")  # the first run is slow; get it over with

    def __call__(self, text: str):
        return self._kokoro.create(text, voice=self._name)[0]
