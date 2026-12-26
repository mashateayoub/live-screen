"""live-screen-talk: speak with Codex about what is on your screen."""

import argparse
import os
import queue
import re
import signal
import sys
import threading
import tomllib
import urllib.request
from collections.abc import Callable
from pathlib import Path

from .brain import Codex, CodexError
from .ears import Ended, Endpointer, SpeechDetector, Started, Transcriber, microphone
from .echo import EchoCanceller, find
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
)


def means_stop(text: str) -> bool:
    return bool(STOP.fullmatch(" ".join(re.findall(r"[a-z]+", text.lower()))))


class Conversation:
    """You talk, it answers. Talking over it silences it at once."""

    def __init__(
        self,
        transcribe: Callable,
        brain,
        mouth: Mouth,
        show: Callable[[str, str], None],
    ):
        self._transcribe = transcribe
        self._brain = brain
        self._mouth = mouth
        self._show = show
        self._heard: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._waiting = 0  # utterances begun but not dealt with yet
        self._turn: threading.Thread | None = None
        self._cancel = threading.Event()
        self._closed = False
        threading.Thread(target=self._work, daemon=True).start()

    def on(self, event: Started | Ended | None) -> None:
        if isinstance(event, Started):
            with self._lock:
                self._waiting += 1
                self._mouth.hold()
            self._mouth.stop()
        elif isinstance(event, Ended):
            self._heard.put(event.audio)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._cancel.set()
            self._mouth.hold()
        self._mouth.stop()

    def _work(self) -> None:
        while True:
            audio = self._heard.get()
            try:
                self._handle(self._transcribe(audio))
            except Exception as error:
                self._show("error", str(error))
            with self._lock:
                self._waiting -= 1
                if not self._waiting and not self._closed:  # nobody is talking any more
                    self._mouth.release()

    def _handle(self, text: str) -> None:
        if self._closed or not re.search(r"\w", text):
            return  # a noise: carry on with whatever was happening
        self._show("you", text)
        self._stop_turn()
        if means_stop(text):
            self._show("status", "stopped")
            return
        with self._lock:
            if self._closed:
                return
            self._cancel = cancel = threading.Event()
        self._turn = threading.Thread(target=self._reply, args=(text, cancel), daemon=True)
        self._turn.start()

    def _stop_turn(self) -> None:
        if self._turn and self._turn.is_alive():
            self._cancel.set()
            self._turn.join()
        self._mouth.stop()  # it may have said more since we were interrupted

    def _reply(self, text: str, cancel: threading.Event) -> None:
        sentences = Sentences()

        def say(parts: list[str]) -> None:
            for part in parts:
                self._show("codex", part)
                self._mouth.say(part)

        try:
            self._brain.ask(text, lambda more: say(sentences.add(more)), cancel)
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
    keep = ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_DATA_DIRS")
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
        print(f"Downloading {name} (once)...")
        part = path.with_suffix(".part")
        urllib.request.urlretrieve(f"{KOKORO}/{name}", part)
        part.rename(path)
    return str(path)


def show(kind: str, text: str) -> None:
    print({"you": "  you: ", "codex": "codex: ", "error": "error: "}.get(kind, "") + text, flush=True)


def converse(args: argparse.Namespace) -> None:
    print("Starting...")
    source, speaker = find("sources", args.microphone), find("sinks", args.speaker)
    detect, endpointer = SpeechDetector(), Endpointer()
    transcribe = Transcriber(args.whisper, str(CACHE))
    echo = codex = mouth = conversation = None
    deaf = args.no_interrupt
    try:
        if not args.hear_only:
            control = args.control or os.environ.get("LIVE_SCREEN_CONTROL") == "1"
            voice = Voice(fetch("kokoro-v1.0.onnx"), fetch("voices-v1.0.bin"), args.voice)
            if not deaf and not args.headphones:
                try:
                    echo = EchoCanceller(source, speaker)
                    source, speaker = echo.microphone, echo.speaker
                except RuntimeError as error:  # answering itself would be worse
                    deaf = True
                    print(f"Can't remove its own voice from the microphone ({error}).")
                    print("It won't listen while it speaks. With headphones, use --headphones.")
            mouth = Mouth(voice, Speaker(device=speaker))
            # An empty folder, so no project's own Codex settings add tools back.
            folder = CACHE / "empty"
            folder.mkdir(parents=True, exist_ok=True)
            codex = Codex(COMMAND, codex_config(control), args.model, cwd=str(folder))
            conversation = Conversation(transcribe, codex, mouth, show)
            print("What you say is turned into text here, then sent to Codex with your screen.")
            print("It can use your mouse and keyboard." if control else "It can only look.")
        print("Listening. Press Ctrl+C to quit.")
        for chunk in microphone(source):
            if deaf and mouth and mouth.speaking:
                chunk = chunk * 0
            event = endpointer.feed(chunk, detect(chunk))
            if conversation:
                conversation.on(event)
            elif isinstance(event, Ended):
                show("you", transcribe(event.audio) or "(nothing)")
    finally:
        for number in QUIT:  # pressing Ctrl+C again must not leave things half closed
            signal.signal(number, signal.SIG_IGN)
        if conversation:
            conversation.close()
        if codex:
            codex.close()
        if echo:
            echo.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", action="store_true", help="let it use the mouse and keyboard")
    parser.add_argument("--headphones", action="store_true",
                        help="use the microphone as it is, without removing its own voice")  # fmt: skip
    parser.add_argument("--no-interrupt", action="store_true",
                        help="stop listening while it speaks")  # fmt: skip
    parser.add_argument("--hear-only", action="store_true",
                        help="only show what it hears; nothing is sent to Codex")  # fmt: skip
    parser.add_argument("--whisper", default="base.en", help="speech model, such as small.en")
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
