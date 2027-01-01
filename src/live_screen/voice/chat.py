"""Say something and hear the answer: the `talk` tool, for an agent's own session."""

import contextlib
import itertools
import os
import threading
import time
from collections.abc import Callable, Iterator

import numpy as np

from .ears import CHUNK, RATE, Ended, Endpointer, SpeechDetector, Started, microphone, transcriber
from .echo import Room, find, is_echo, remove_echo
from .live import LiveText, live_text
from .mouth import Mouth, Sentences, Speaker, Voice
from .talk import CACHE, ECHO, MOMENT, fetch, hearing, means_stop, unfinished

LIMIT = 45  # seconds: Codex gives up on a tool after 60, and hearing the words takes some


class Chat:
    """One call: speak, then listen until you have answered. You can talk over it."""

    def __init__(
        self,
        transcribe: Callable,
        mouth: Mouth,
        listen: Callable,  # opens the microphone, as chunks, for as long as a `with` lasts
        detect: Callable,
        echo: bool = True,  # could the microphone pick up what we say?
        live: LiveText | None = None,  # shows the words while they are spoken
    ):
        self._transcribe = transcribe
        self._mouth = mouth
        self.listen = listen
        self._detect = detect
        self._echo = echo
        self._live = live
        self.busy = threading.Lock()

    def talk(self, say: str, wait: float, cancelled: threading.Event) -> str:
        if not self.busy.acquire(blocking=False):
            raise RuntimeError("Another talk call is already running.")
        try:
            if cancelled.is_set():  # such as while the models were loading
                return ""
            if wait <= 0:
                self._say(say)
                self._finish(cancelled)
                return "Said."
            with self.listen() as chunks:
                first = next(chunks)  # recording now, so a quick answer isn't missed
                self._say(say)
                return self._hear(itertools.chain([first], chunks), wait, say, cancelled)
        finally:
            self._mouth.stop()
            if self._live:
                self._live.clear()
            self.busy.release()

    def _say(self, text: str) -> None:
        sentences = Sentences()
        for part in [*sentences.add(text), *sentences.flush()]:
            self._mouth.say(part)
        self._mouth.release()

    def _finish(self, cancelled: threading.Event) -> None:
        end = time.monotonic() + LIMIT
        while self._mouth.speaking and time.monotonic() < end and not cancelled.wait(0.05):
            pass

    def _hear(self, chunks: Iterator, wait: float, say: str, cancelled: threading.Event) -> str:
        endpointer = Endpointer()
        words: list[str] = []
        speaking_then: list[str] = []  # what we were saying as they began
        talking = over = cut = False
        length = silence = 0.0
        step = CHUNK / RATE
        # By the clock too: recognising takes time, while the recording piles up.
        deadline = time.monotonic() + LIMIT
        for chunk in chunks:
            if cancelled.is_set():
                return ""
            length += step
            event = endpointer.feed(chunk, self._detect(chunk))
            last = length >= LIMIT or time.monotonic() >= deadline
            if last:
                event = endpointer.flush() or event
            if self._live:
                self._live.hear(chunk, event)
            if isinstance(event, Started):
                talking = True
                cut = self._mouth.speaking  # were we still going?
                speaking_then = self._mouth.lately(ECHO)
                self._mouth.hold()
            elif isinstance(event, Ended):
                talking, silence = False, 0.0
                text = self._transcribe(event.audio, say[-200:])
                if self._new(text, speaking_then):
                    over = over or cut
                    self._mouth.stop()
                    words.append(text)
                    if not unfinished(text):
                        break
                else:
                    self._mouth.release()
                    if self._live:
                        self._live.clear()
            elif not talking and not self._mouth.speaking:
                silence += step
                if silence >= (MOMENT if words else wait):
                    break
            if last or time.monotonic() >= deadline:
                break
        if not words:
            return "The user said nothing."
        heard = f'They said: "{" ".join(words)}"'
        if over:
            return f"The user spoke over you and may not have heard all of it. {heard}"
        return f"The user{heard.removeprefix('They')}"

    def _new(self, text: str, speaking_then: list[str]) -> bool:
        """Is this the user's, not a noise or our own voice?"""
        if not any(c.isalnum() for c in text):
            return False
        return means_stop(text) or not (self._echo and is_echo(text, speaking_then))


def build(show: Callable[[str, str], None], env=os.environ) -> Chat:
    """With the real models and devices. Takes some seconds. `show` gets the live text."""
    source = find("sources", env.get("LIVE_SCREEN_MICROPHONE"))
    speaker = find("sinks", env.get("LIVE_SCREEN_SPEAKER"))
    headphones = env.get("LIVE_SCREEN_HEADPHONES") == "1"
    detector = SpeechDetector()
    transcribe = transcriber(hearing(env), CACHE)
    voice = Voice(
        fetch("kokoro-v1.0.onnx"),
        fetch("voices-v1.0.bin"),
        env.get("LIVE_SCREEN_SPOKEN_VOICE", "af_heart"),
    )
    mouth = Mouth(voice, Speaker(device=speaker))

    @contextlib.contextmanager
    def listen():
        room = None
        if not headphones:
            with contextlib.suppress(RuntimeError):
                room = Room(source, speaker)
        chunks = remove_echo(room) if room else microphone(source)
        if not room and not headphones:  # it would hear itself: wait until it has finished
            chunks = (chunk * 0 if mouth.speaking else chunk for chunk in chunks)
        try:
            yield chunks
        finally:
            if room:
                room.close()
            chunks.close()

    live = live_text(env.get("LIVE_SCREEN_LIVE_TEXT"), show, CACHE)
    return Chat(transcribe, mouth, listen, detector, echo=not headphones, live=live)
