"""Show your words while you speak. Only for display: what the agent gets comes from the
main speech model, once you have finished.

The idea, and the choice of TinyASR for it, come from Hush (github.com/GuigsEvt/hush). TinyASR
is a small Rust library, which scripts/build-live-text.sh builds.
"""

import ctypes as c
import gzip
import json
import sys
import threading
from collections.abc import Callable
from pathlib import Path

import numpy as np

from .ears import RATE, Ended, Started, download

LIBRARY = "libtinyasr.so"
VERSION = 10  # of the library's interface
MODEL = "TelegramMessenger/TinyASR"
REVISION = "0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239"
PACKS = {
    "en": "en-es-it-pt", "es": "en-es-it-pt", "it": "en-es-it-pt", "pt": "en-es-it-pt",
    "fr": "fr-de", "de": "fr-de",
}  # fmt: skip
SURE = 2 * RATE  # samples needed to tell which language it is

_text, _size, _object, _floats = c.c_char_p, c.c_size_t, c.c_void_p, c.POINTER(c.c_float)
FUNCTIONS = {
    "tinyasr_version": (c.c_uint32, []),
    "tinyasr_load": (_object, [_text, _size, _text, _size, _text, _size]),
    "tinyasr_session_new": (_object, [_object, _text, _object, c.c_uint32, c.c_int, _text, _size]),
    "tinyasr_session_push": (_text, [_object, _floats, _size]),
    "tinyasr_session_free": (None, [_object]),
    "tinylid_load": (_object, [_text, _size]),
    "tinylid_set_vad": (c.c_int32, [_object, _text, _size]),
    "tinylid_detect": (c.c_int32, [_object, _floats, _size, _text, _text, _size, _floats]),
}


class TinyAsr:
    """The library and its models. Takes the language it is told; `detect` tells which."""

    def __init__(self, languages: list[str], folder: Path):
        unknown = [name for name in languages if name not in PACKS]
        if unknown or not languages:
            raise RuntimeError(f"it knows {', '.join(PACKS)}, not {', '.join(unknown) or 'nothing'}")
        path = folder / LIBRARY
        if not path.exists():
            raise RuntimeError(f"{path} is missing. To make it, run scripts/build-live-text.sh")
        self._library = c.CDLL(str(path))
        for name, (result, arguments) in FUNCTIONS.items():
            function = getattr(self._library, name)
            function.restype, function.argtypes = result, arguments
        if self._library.tinyasr_version() != VERSION:
            raise RuntimeError(f"{path} is another version. Run scripts/build-live-text.sh again")
        self.languages = languages
        names = {PACKS[name] for name in languages}
        files = ["silero_vad.onnx.gz", *(f"{name}.tzf.gz" for name in names)]
        if len(languages) > 1:
            files.append("tinylid.bin.gz")
        models = download(MODEL, REVISION, [f"models/{file}" for file in files], folder) / "models"
        read = lambda file: gzip.decompress((models / file).read_bytes())  # noqa: E731
        voices = read("silero_vad.onnx.gz")
        self._packs = {}
        for name in names:
            data, error = read(f"{name}.tzf.gz"), c.create_string_buffer(512)
            pack = self._library.tinyasr_load(data, len(data), voices, len(voices), error, 512)
            if not pack:
                raise RuntimeError(error.value.decode())
            self._packs[name] = pack
        self._detector = None
        if len(languages) > 1:
            data = read("tinylid.bin.gz")
            self._detector = self._library.tinylid_load(data, len(data))
            if not self._detector:
                raise RuntimeError("the language detector could not be loaded")
            self._library.tinylid_set_vad(self._detector, voices, len(voices))

    def detect(self, audio: np.ndarray) -> str | None:
        """Which of our languages is it? None if it hears no speech."""
        found = c.create_string_buffer(32)
        known = ",".join(self.languages).encode()
        ok = self._library.tinylid_detect(self._detector, *_samples(audio), known, found, 32, None)
        return found.value.decode() if ok == 1 else None

    def start(self, language: str) -> "Session":
        error = c.create_string_buffer(512)
        session = self._library.tinyasr_session_new(
            self._packs[PACKS[language]], language.encode(), None, 0, 0, error, 512
        )
        if not session:
            raise RuntimeError(error.value.decode())
        return Session(self._library, session)


class Session:
    """One utterance: the sentences it is sure of, and the one it may still change."""

    def __init__(self, library, session: int):
        self._library, self._session = library, session
        self._sure: list[dict] = []
        self._open: list[dict] = []

    def push(self, audio: np.ndarray) -> tuple[str, str]:
        events = self._library.tinyasr_session_push(self._session, *_samples(audio))
        for event in json.loads(events or b"[]"):
            if event["type"] == "commit":
                self._sure += event["words"]
                self._open = []
            elif event["type"] == "partial":
                self._open = event["open"] + event["tail"]
        return _join(self._sure), _join(self._open)

    def close(self) -> None:
        self._library.tinyasr_session_free(self._session)


def _samples(audio: np.ndarray):
    audio = np.ascontiguousarray(audio, dtype=np.float32)
    return audio.ctypes.data_as(_floats), len(audio)  # the pointer keeps the array alive


def _join(words: list[dict]) -> str:
    return "".join(("" if w.get("join") else " ") + w["text"] for w in words).strip()


class LiveText:
    """Follows what is said on a thread of its own, so hearing never waits for it."""

    def __init__(self, engine, show: Callable[[str, str], None]):
        self._engine = engine
        self._show = show  # with the text that is final, and the rest
        self._language = engine.languages[0]
        self._cond = threading.Condition()
        self._waiting: list[np.ndarray] = []  # said, but not looked at yet
        self._turn = 0  # increases when an utterance starts, ends or is dropped
        self._talking = False
        self._shown: tuple[str, str] | None = None
        threading.Thread(target=self._work, daemon=True).start()

    def hear(self, chunk: np.ndarray, event: Started | Ended | None) -> None:
        """Give it every chunk, with what the Endpointer said about it."""
        with self._cond:
            if self._engine is None:  # it failed
                return
            if isinstance(event, Started):
                self._turn += 1
                self._talking, self._waiting = True, [event.audio]
            elif isinstance(event, Ended):  # the words stay until the next ones, or clear()
                self._turn += 1
                self._talking, self._waiting = False, []
            elif self._talking:
                self._waiting.append(chunk)
            self._cond.notify()

    def clear(self) -> None:
        """Take the words off the screen, also those it is still working on."""
        with self._cond:
            self._turn += 1
            self._talking, self._waiting = False, []
            self._put("", "")

    def _put(self, sure: str, rest: str) -> None:
        if (sure, rest) != self._shown:  # most chunks bring nothing new
            self._shown = (sure, rest)
            self._show(sure, rest)

    def _work(self) -> None:
        try:
            self._follow()
        except Exception as error:  # speaking and hearing go on without it
            print(f"No more live text: {error}", file=sys.stderr, flush=True)
            with self._cond:
                self._engine = None
                self.clear()

    def _follow(self) -> None:
        turn, session, heard = 0, None, []
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._waiting)
                audio, self._waiting = np.concatenate(self._waiting), []  # all, if we are behind
                new, turn = turn != self._turn, self._turn
            if new:
                if session:
                    session.close()
                session = self._engine.start(self._language)
                heard = [] if len(self._engine.languages) > 1 else None
            words = session.push(audio)
            if heard is not None:
                heard.append(audio)
                if sum(map(len, heard)) >= SURE:
                    so_far, heard = np.concatenate(heard), None
                    language = self._engine.detect(so_far) or self._language
                    if language != self._language:  # begin again in that one
                        self._language = language
                        session.close()
                        session = self._engine.start(language)
                        words = session.push(so_far)
            with self._cond:
                if turn == self._turn:
                    self._put(*words)


def live_text(names: str | None, show: Callable[[str, str], None], folder: Path) -> LiveText | None:
    """`names` is the languages you speak, such as "en,fr". Without it, no live text."""
    languages = [name.strip().lower() for name in (names or "").split(",") if name.strip()]
    if not languages:
        return None
    try:
        return LiveText(TinyAsr(languages, folder), show)
    except Exception as error:  # voice works as well without it
        print(f"No live text: {error}", file=sys.stderr, flush=True)
        return None
