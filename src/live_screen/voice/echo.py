"""Take what the speakers play out of what the microphone hears.

WebRTC's echo canceller is given both, and leaves the person in the room. PipeWire has
one too, but the version it is built with here fails once sound takes 60 ms or more to
reach the microphone, as with a monitor's speakers, and it only knows our own voice.
"""

import contextlib
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Iterable, Iterator
from difflib import SequenceMatcher

import numpy as np
from livekit import rtc

from .ears import CHUNK, RATE

FRAME = RATE // 100  # 10 ms, the only size the echo canceller takes


class Room:
    """The microphone and what the speakers play, as two channels of one recording.

    Two recordings drift apart: a busy computer drops bits of one and not of the other.
    """

    def __init__(self, microphone: str | None, speaker: str | None):
        self._wanted = {"FL": microphone, "FR": speaker}
        self._ports: dict[str, list[str]] = {"FL": [], "FR": []}
        self._channels = {"FL": 1, "FR": 1}
        self._name = f"live-screen-{os.getpid()}"
        self._closed = threading.Event()
        command = [
            "pw-record", "--target=0", f"--rate={RATE}", "--channels=2", "--format=f32",
            "--latency=32ms", "-P", f"{{ node.name={self._name} node.autoconnect=false }}", "-",
        ]  # fmt: skip
        try:
            self._recorder = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL
            )
        except OSError as error:
            raise RuntimeError(str(error)) from None
        try:
            end = time.monotonic() + 5
            while f"{self._name}:input_FR" not in _run("pw-link", "-i"):
                if time.monotonic() > end:
                    raise RuntimeError("pw-record did not start")
                time.sleep(0.05)
            self.connect()
        except BaseException:
            self.close()
            raise
        threading.Thread(target=self._follow, daemon=True).start()

    def connect(self) -> None:
        """Link the devices, or the ones that are the default by now."""
        available = _run("pw-link", "-o").splitlines()
        problem = None
        for side in self._wanted:
            try:
                self._connect(side, available)
            except RuntimeError as error:  # the other one can still be followed
                problem = problem or error
        if problem:
            raise problem

    def _connect(self, side: str, available: list[str]) -> None:
        default = _run("pactl", "get-default-source" if side == "FL" else "get-default-sink")
        devices = [self._wanted[side] or default]
        if side == "FR" and default not in devices:
            devices.append(default)  # where other programs play
        ports, channels = [], 1
        for device in devices:
            kind = "monitor" if side == "FR" or device.endswith(".monitor") else "capture"
            start = f"{device.removesuffix('.monitor')}:{kind}_"
            found = [port for port in available if port.startswith(start)]
            if not found:
                raise RuntimeError(f"cannot record {device}")
            ports += found
            # Linked ports are added up; a stereo device has two.
            channels = max(channels, len(found))
        for port in self._ports[side]:
            if port not in ports:
                with contextlib.suppress(RuntimeError):  # unplugged
                    _run("pw-link", "-d", port, f"{self._name}:input_{side}")
        for port in ports:  # again each time, in case it was unplugged for a while
            try:
                _run("pw-link", port, f"{self._name}:input_{side}")
            except RuntimeError as error:
                if "File exists" not in str(error):  # linked already
                    raise
        self._ports[side], self._channels[side] = ports, channels

    def _follow(self) -> None:
        problem = ""
        while not self._closed.wait(2):
            before, problem = problem, ""
            try:
                self.connect()
            except RuntimeError as error:
                problem = str(error)
            if problem != before and not self._closed.is_set():
                print(f"Sound: {problem or 'working again'}.", file=sys.stderr, flush=True)

    def __iter__(self) -> Iterator[tuple[np.ndarray, np.ndarray]]:
        size = CHUNK * 2 * 4
        while len(data := self._recorder.stdout.read(size)) == size:
            both = np.frombuffer(data, dtype=np.float32).reshape(-1, 2)
            yield both[:, 0] / self._channels["FL"], both[:, 1] / self._channels["FR"]
        raise RuntimeError("The microphone stopped.")

    def close(self) -> None:
        self._closed.set()
        self._recorder.kill()  # with nobody reading, it may be stuck and deaf to more
        self._recorder.wait()


def remove_echo(sound: Iterable[tuple[np.ndarray, np.ndarray]]) -> Iterator[np.ndarray]:
    """From chunks of (microphone, speakers) to the microphone alone."""
    # Its noise suppression would also remove some of your words when you talk over a video.
    canceller = rtc.AudioProcessingModule(echo_cancellation=True, high_pass_filter=True)
    heard = played = clean = np.empty(0, dtype=np.float32)
    for microphone, speakers in sound:
        heard, played = np.concatenate([heard, microphone]), np.concatenate([played, speakers])
        while len(heard) >= FRAME:
            frame, heard = _frame(heard[:FRAME]), heard[FRAME:]
            canceller.process_reverse_stream(_frame(played[:FRAME]))
            played = played[FRAME:]
            canceller.set_stream_delay_ms(0)  # it works the real one out
            canceller.process_stream(frame)  # in place
            samples = np.frombuffer(frame.data, dtype=np.int16).astype(np.float32) / 32768
            clean = np.concatenate([clean, samples])
        while len(clean) >= CHUNK:
            yield clean[:CHUNK]
            clean = clean[CHUNK:]


def _frame(samples: np.ndarray) -> rtc.AudioFrame:
    data = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
    return rtc.AudioFrame(bytearray(data.tobytes()), RATE, 1, FRAME)


REFUSALS = {"no", "not", "dont", "stop", "cancel", "wait", "non", "pas", "arrête", "arrêtez", "annule"}


def is_echo(heard: str, spoken: list[str]) -> bool:
    """Is this a piece of what we were just saying? For the little that still gets through."""
    words, said = _words(heard), _words(" ".join(spoken))
    if not words or len(words) <= 3 and any(map(_refuses, words)):  # never lose one of those
        return False
    if len(words) == 1:
        return words[0] in said
    return any(_same(words, said[i : i + len(words)]) for i in range(len(said) - len(words) + 1))


def _same(heard: list[str], said: list[str]) -> bool:
    """Give or take one word in five, and small spelling differences. But never a "not"."""
    if [_refuses(word) for word in heard] != [_refuses(word) for word in said]:
        return False
    alike = [
        a == b or SequenceMatcher(None, a, b).ratio() >= 0.8
        for a, b in zip(heard, said, strict=True)
    ]
    return alike.count(False) <= len(heard) // 5


def _refuses(word: str) -> bool:
    return word in REFUSALS or word.endswith("n't")


def _words(text: str) -> list[str]:
    # The "non-" of "non-blocking" is not the French no.
    return re.findall(r"\bnon-(?=\w)|[\w']+", text.lower().replace("’", "'"))


def find(kind: str, wanted: str | None) -> str | None:
    """The name of a device given by name or number. `kind` is "sources" or "sinks"."""
    if wanted is None:
        return None
    for line in _run("pactl", "list", "short", kind).splitlines():
        number, name = line.split("\t")[:2]
        if wanted in (number, name):
            return name
    raise RuntimeError(f"There is no {wanted!r}. To see the names: pactl list short {kind}")


def _run(*command: str) -> str:
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL,
            env=os.environ | {"LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(str(error)) from None
    if done.returncode:
        raise RuntimeError(done.stderr.strip() or f"{command[0]} failed")
    return done.stdout.strip()
