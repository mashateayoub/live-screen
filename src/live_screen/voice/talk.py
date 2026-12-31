"""live-screen-talk: speak with Codex about what is on your screen."""

import argparse
import os
import queue
import re
import shutil
import signal
import sys
import threading
import tomllib
import urllib.request
from collections.abc import Callable
from pathlib import Path

from .brain import Codex, CodexError
from .ears import Ended, Endpointer, SpeechDetector, Started, microphone, transcriber
from .echo import Room, find, is_echo, remove_echo
from .live import live_text
from .mouth import Mouth, Sentences, Speaker, Voice

CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "live-screen/voice"
KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1"
# Codex's own ways to reach files, the web, other apps and other agents. "read-only" alone
# would still let it read any file and say what is in it, past the hidden-apps filter.
OFF = [
    "shell_tool", "unified_exec", "view_image", "image_generation", "apps", "plugins",
    "browser_use", "in_app_browser", "computer_use", "multi_agent", "multi_agent_v2",
    "memories", "goals",
]  # fmt: skip
COMMAND = ["codex", "app-server", *(word for name in OFF for word in ("--disable", name))]
QUIT = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)  # Ctrl+C, kill, closing the terminal
STOP = re.compile(
    r"((ok|okay|no|please|just) )*(stop|cancel|enough|quiet|be quiet|shut up|never ?mind)"
    r"( (it|that|now|please|talking|stop))*"
    r"|((ok|non|bon|s il te plaît|s il vous plaît) )*"
    r"(stop|arrête|arrêtez|annule|annulez|ça suffit|tais toi|taisez vous|laisse tomber)"
    r"( (ça|tout|maintenant|de parler|s il te plaît|s il vous plaît|stop|arrête))*"
)


def hearing(env=os.environ) -> str:
    """The speech model to use. LIVE_SCREEN_WHISPER is what the setting was called in 0.4."""
    return env.get("LIVE_SCREEN_HEARING") or env.get("LIVE_SCREEN_WHISPER") or "parakeet"


def means_stop(text: str) -> bool:
    return bool(STOP.fullmatch(" ".join(re.findall(r"[^\W\d_]+", text.lower()))))


def unfinished(text: str) -> bool:
    """Does it sound as if more is coming? The speech models end a whole sentence with a mark."""
    return text.endswith(("...", "…")) or not text.endswith((".", "!", "?"))


ECHO = 0.7  # seconds after a sentence in which we may still hear it. You answer about then
MOMENT = 0.7  # seconds to go on after an unfinished sentence


class Conversation:
    """You talk, it answers. Any sound pauses it; only words from you cancel anything."""

    def __init__(
        self,
        transcribe: Callable,
        brain,
        mouth: Mouth,
        show: Callable[[str, str], None],
        echo: bool = True,
    ):
        self._transcribe = transcribe
        self._brain = brain
        self._mouth = mouth
        self._show = show
        self._echo = echo  # could the microphone pick up what we say?
        self._heard: queue.Queue = queue.Queue()
        self._cond = threading.Condition()
        self._waiting = 0  # utterances begun but not dealt with yet
        self._speech: list[str] = []  # what we were saying as the latest one began
        self._unsent: list[str] = []  # what you said and Codex has not been asked yet
        self._reply_text = ""
        self._turn: threading.Thread | None = None
        self._cancel = threading.Event()
        self._closed = False
        threading.Thread(target=self._work, daemon=True).start()

    def on(self, event: Started | Ended | None) -> None:
        if isinstance(event, Started):
            with self._cond:
                self._waiting += 1
                self._speech = self._mouth.lately(ECHO)
                self._mouth.hold()
                self._cond.notify_all()
        elif isinstance(event, Ended):
            self._heard.put((event.audio, self._speech))

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cancel.set()
            self._mouth.hold()
            self._cond.notify_all()
        self._mouth.stop()

    def _work(self) -> None:
        while True:
            audio, speech = self._heard.get()
            try:
                self._handle(self._transcribe(audio, self._reply_text), speech)
            except Exception as error:
                self._show("error", str(error))
            with self._cond:
                self._waiting -= 1
            self._go_on()

    def _handle(self, text: str, speech: list[str]) -> None:
        if self._closed or not re.search(r"\w", text):
            return  # a noise: carry on with whatever was happening
        stop = means_stop(text)
        if not stop and self._echo and is_echo(text, speech):
            self._show("status", f"  (its own voice: {text})")
            return
        self._show("you", text)
        self._stop_turn()
        if stop:
            self._unsent = []
            self._show("status", "stopped")
        else:
            self._unsent.append(text)

    def _go_on(self) -> None:
        """Ask what was said, or resume talking, unless you have begun to speak again."""
        with self._cond:
            if self._unsent and unfinished(self._unsent[-1]):
                self._cond.wait_for(lambda: self._waiting or self._closed, MOMENT)
            if self._waiting or self._closed:
                return
            text, self._unsent = " ".join(self._unsent), []
            if text:
                self._cancel = cancel = threading.Event()
            self._mouth.release()
        if text:
            self._turn = threading.Thread(target=self._reply, args=(text, cancel), daemon=True)
            self._turn.start()

    def _stop_turn(self) -> None:
        if self._turn and self._turn.is_alive():
            self._cancel.set()
            self._turn.join()
        self._mouth.stop()  # it may have said more since we were interrupted

    def _reply(self, text: str, cancel: threading.Event) -> None:
        sentences = Sentences()

        said: list[str] = []

        def say(parts: list[str]) -> None:
            for part in parts:
                said.append(part)
                self._reply_text = " ".join(said)[-200:]  # its names are likely to come up
                self._show("codex", part)
                self._mouth.say(part)

        try:
            end = self._brain.ask(text, lambda more: say(sentences.add(more)), cancel)
            if end == "unsent":  # you went on: ask it together with that
                self._unsent.insert(0, text)
            if not cancel.is_set():
                say(sentences.flush())
        except CodexError as error:
            if not cancel.is_set():
                say([f"Something went wrong. {error}"])


def codex_config(control: bool) -> dict:
    """Only live-screen: a misheard sentence must not reach your other tools."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        others = tomllib.loads((home / "config.toml").read_text()).get("mcp_servers", {})
    except (OSError, tomllib.TOMLDecodeError):
        others = {}
    keep = ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_DATA_DIRS",
            "XDG_CURRENT_DESKTOP")  # fmt: skip
    env = {k: v for k, v in os.environ.items() if v and (k in keep or k.startswith("LIVE_SCREEN_"))}
    env["LIVE_SCREEN_CONTROL"] = "1" if control else "0"
    return {
        **{f"mcp_servers.{name}.enabled": False for name in others if name != "live-screen"},
        "web_search": "disabled",
        "agents.enabled": False,
        # And if a tool that touches files is ever left on, it can't read any of yours.
        "default_permissions": "live-screen-voice",
        "permissions.live-screen-voice.filesystem": {":minimal": "read"},
        "mcp_servers.live-screen.enabled": True,
        "mcp_servers.live-screen.command": sys.executable,
        "mcp_servers.live-screen.args": ["-c", "from live_screen.server import main; main()"],
        "mcp_servers.live-screen.env": env,
        # There is no way to answer a permission question by voice. --control is the consent.
        "mcp_servers.live-screen.default_tools_approval_mode": "approve",
    }


def fetch(name: str) -> str:
    path = CACHE / name
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        print(f"Downloading {name} (once)...", file=sys.stderr)
        part = path.with_suffix(".part")
        urllib.request.urlretrieve(f"{KOKORO}/{name}", part)
        part.rename(path)
    return str(path)


CLEAR = "\r\x1b[K"  # wipes the live text off the line
GREY, PLAIN = "\x1b[2m", "\x1b[0m"


def show(kind: str, text: str) -> None:
    label = {"you": "  you: ", "codex": "codex: ", "error": "error: "}.get(kind, "")
    print((CLEAR if sys.stdout.isatty() else "") + label + text, flush=True)


def show_live(sure: str, rest: str) -> None:
    """On the last line of the terminal, to be replaced by what was really heard."""
    if sys.stdout.isatty():
        room = shutil.get_terminal_size().columns - len("  ... ") - 1
        text = f"{sure} {rest}".strip()[-room:]
        final = max(0, len(text) - len(rest))
        text = f"  ... {text[:final]}{GREY}{text[final:]}{PLAIN}" if text else ""
        print(CLEAR + text, end="", flush=True)


def converse(args: argparse.Namespace) -> None:
    print("Starting...")
    source, speaker = find("sources", args.microphone), find("sinks", args.speaker)
    detect, endpointer = SpeechDetector(), Endpointer()
    transcribe = transcriber(args.hearing, CACHE)
    live = live_text(args.live_text, show_live, CACHE)
    speech = fetch("kokoro-v1.0.onnx"), fetch("voices-v1.0.bin")  # so that one run gets it all
    room = codex = mouth = conversation = None
    deaf = args.no_interrupt
    try:
        if not args.hear_only:
            control = args.control or os.environ.get("LIVE_SCREEN_CONTROL") == "1"
            voice = Voice(*speech, args.voice)
            mouth = Mouth(voice, Speaker(device=speaker))
            # An empty folder, so no project's own Codex settings add tools back.
            folder = CACHE / "empty"
            folder.mkdir(parents=True, exist_ok=True)
            codex = Codex(COMMAND, codex_config(control), args.model, cwd=str(folder), control=control)
            conversation = Conversation(transcribe, codex, mouth, show, not args.headphones)
            print("What you say is turned into text here, then sent to Codex with your screen.")
            print("It can use your mouse and keyboard." if control else "It can only look.")
            if not args.headphones:
                try:  # last, because it records from now on
                    room = Room(source, speaker)
                except RuntimeError as error:  # answering itself would be worse
                    deaf = True
                    print(f"Can't tell what the speakers play ({error}).")
                    print("It won't listen while it speaks, and takes a video or music for you.")
                    print("With headphones, use --headphones.")
        print("Listening. Press Ctrl+C to quit.")
        for chunk in remove_echo(room) if room else microphone(source):
            if deaf and mouth and mouth.speaking:
                chunk = chunk * 0
            event = endpointer.feed(chunk, detect(chunk))
            if live:
                live.hear(chunk, event)
                if isinstance(event, Ended):
                    live.clear()
            if conversation:
                conversation.on(event)
            elif isinstance(event, Ended):
                show("you", transcribe(event.audio) or "(nothing)")
    finally:
        for number in QUIT:  # pressing Ctrl+C again must not leave things half closed
            signal.signal(number, signal.SIG_IGN)
        if conversation:
            conversation.close()
        if room:
            room.close()
        if codex:
            codex.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", action="store_true", help="let it use the mouse and keyboard")
    parser.add_argument("--headphones", action="store_true",
                        help="use the microphone as it is, without removing what the speakers play")  # fmt: skip
    parser.add_argument("--no-interrupt", action="store_true",
                        help="stop listening while it speaks")  # fmt: skip
    parser.add_argument("--hear-only", action="store_true",
                        help="only show what it hears; nothing is sent to Codex")  # fmt: skip
    parser.add_argument("--hearing", "--whisper", default=hearing(), metavar="MODEL",
                        help='speech model: "parakeet" (default), or a Whisper one such as base.en')  # fmt: skip
    parser.add_argument("--live-text", default=os.environ.get("LIVE_SCREEN_LIVE_TEXT"),
                        metavar="LANGUAGES",
                        help='show your words while you speak them, in these languages: "en,fr"')  # fmt: skip
    parser.add_argument("--voice", default="af_heart", help="Kokoro voice")
    parser.add_argument("--model", help="Codex model (default: yours)")
    parser.add_argument("--microphone", help="PulseAudio source")
    parser.add_argument("--speaker", help="PulseAudio sink")
    args = parser.parse_args()

    for number in QUIT:
        signal.signal(number, signal.default_int_handler)
    problem = ""
    try:
        converse(args)
    except KeyboardInterrupt:
        print()
    except (CodexError, RuntimeError, OSError) as error:
        problem = str(error)
    if problem:
        print(problem, file=sys.stderr)
    # A speech model may be in the middle of a sentence on another thread, and shutting
    # Python down under it aborts. Everything is closed by now, so just leave.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(1 if problem else 0)


if __name__ == "__main__":
    main()
