"""A running conversation with Codex, through `codex app-server`."""

import contextlib
import json
import queue
import subprocess
import threading
from collections.abc import Callable

PERSONA = (
    "You are talking with the user by voice, and your replies are read out loud. "
    "Answer in one or two short, plain sentences. No Markdown, lists, code or links. "
    "Each message comes with a picture of the user's screen taken as they finished "
    "speaking, so answer from it, and call see_screen only if you need a newer one. "
    "Before using other tools, say in a few words what you are about to do. "
    "The words come from speech recognition and may contain mistakes: if a request is "
    "unclear, or would send, buy, delete or agree to something, ask first. "
    "Nothing can be uploaded to you and you can't read files, so never offer that. "
    "If there is something you can't or won't do, say so once in a few words. "
)
LOOK = (
    "You can only look at the screen: you can't click, type or open anything. If asked to, say "
    "that it works after restarting with --control."
)
CONTROL = (
    "The user is at this computer, watching. If they ask you to press play on a page or in "
    "an app they have open, such as YouTube or Spotify, click it as you would any other "
    "button: it plays for them, on their own computer."
)


PATIENCE = 60  # seconds to wait for a reply from Codex


class CodexError(RuntimeError):
    pass


class Codex:
    def __init__(
        self,
        command: list[str],
        config: dict,
        model: str | None = None,
        effort: str = "low",
        cwd: str | None = None,
        control: bool = False,
    ):
        self._effort = effort
        self._instructions = PERSONA + (CONTROL if control else LOOK)
        self._lock = threading.Lock()  # guards writing, and the table of replies
        self._replies: dict[int, queue.Queue] = {}
        self._last = 0
        self._events: queue.Queue = queue.Queue()
        self._gone = False
        self._process = subprocess.Popen(
            command, cwd=cwd, text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True,  # Ctrl+C is for us; we close it when we are ready
        )  # fmt: skip
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self._start(config, model)
        except BaseException:  # Ctrl+C too: nobody else can close it yet
            self.close()
            raise

    def _start(self, config: dict, model: str | None) -> None:
        self.call(
            "initialize",
            {
                "clientInfo": {"name": "live-screen", "version": "0"},
                "capabilities": {"experimentalApi": True},
            },
        )
        self._write({"method": "initialized"})
        settings = {
            "ephemeral": True,
            "approvalPolicy": "never",
            "developerInstructions": self._instructions,
            "config": config,
        }
        if model:
            settings["model"] = model
        self._thread = self.call("thread/start", settings)["thread"]["id"]

    def call(self, method: str, params: dict, timeout: float | None = None) -> dict:
        reply: queue.Queue = queue.Queue()
        with self._lock:
            if self._gone:
                raise CodexError("Codex has stopped.")
            self._last += 1
            number = self._last
            self._replies[number] = reply
        self._write({"method": method, "id": number, "params": params})
        try:
            message = reply.get(timeout=timeout or PATIENCE)
        except queue.Empty:
            raise CodexError(f"Codex did not answer ({method}).") from None
        finally:
            with self._lock:
                self._replies.pop(number, None)
        if message is None:
            raise CodexError("Codex has stopped.")
        if "error" in message:
            raise CodexError(message["error"].get("message", "Codex refused."))
        return message["result"]

    def look(self) -> list[dict]:
        """What see_screen returns now, as message input. Codex uses the same server, so
        both see the same monitor, with the same windows hidden."""
        try:
            result = self.call(
                "mcpServer/tool/call",
                {
                    "threadId": self._thread,
                    "server": "live-screen",
                    "tool": "see_screen",
                    "arguments": {},
                },
            )
        except CodexError as error:
            if self._gone:
                raise
            return [{"type": "text", "text": f"(No picture of the screen: {error})"}]
        found = []
        for part in result["content"]:
            if part["type"] == "image":
                url = f"data:{part['mimeType']};base64,{part['data']}"
                found.append({"type": "image", "url": url})
            elif part["type"] == "text":
                found.append({"type": "text", "text": part["text"]})
        return found

    def ask(
        self, text: str, on_text: Callable[[str], None], cancel: threading.Event | None = None
    ) -> str:
        """Send what the user said, with the screen. Calls on_text as the reply arrives.

        Returns "completed", or if `cancel` was set "interrupted", or "unsent" if Codex
        never got the question.
        """
        cancel = cancel or threading.Event()
        self._events = events = queue.Queue()
        screen = self.look()
        if cancel.is_set():
            return "unsent"
        turn = self.call(
            "turn/start",
            {
                "threadId": self._thread,
                "effort": self._effort,
                "input": [{"type": "text", "text": text}, *screen],
            },
        )["turn"]["id"]
        told = False
        while True:
            if cancel.is_set() and not told:
                told = True
                with contextlib.suppress(CodexError):  # it may have just finished
                    self.call("turn/interrupt", {"threadId": self._thread, "turnId": turn})
            try:
                message = events.get(timeout=0.05)
            except queue.Empty:
                continue
            if message is None:
                raise CodexError("Codex has stopped.")
            method, params = message["method"], message.get("params", {})
            if method == "turn/completed" and params["turn"]["id"] == turn:
                status = params["turn"]["status"]
                if status == "failed":
                    error = params["turn"].get("error") or {}
                    raise CodexError(error.get("message", "Codex could not finish."))
                return status
            if params.get("turnId") != turn or cancel.is_set():
                continue
            if method == "item/agentMessage/delta":
                on_text(params["delta"])
            elif method == "item/completed" and params["item"]["type"] == "agentMessage":
                on_text("\n")

    def close(self) -> None:
        self._process.terminate()
        try:
            self._process.wait(3)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()

    def _write(self, message: dict) -> None:
        with self._lock:
            try:
                self._process.stdin.write(json.dumps(message) + "\n")
                self._process.stdin.flush()
            except (BrokenPipeError, ValueError):
                raise CodexError("Codex has stopped.") from None

    def _read(self) -> None:
        for line in self._process.stdout:
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "method" not in message:
                with self._lock:
                    reply = self._replies.get(message.get("id"))
                if reply:
                    reply.put(message)
            elif "id" in message:  # Codex wants permission for something: never by voice
                with contextlib.suppress(CodexError):
                    self._write(
                        {"id": message["id"], "error": {"code": -32601, "message": "Not allowed."}}
                    )
            else:
                self._events.put(message)
        with self._lock:
            self._gone = True
            waiting = list(self._replies.values())
        for reply in waiting:
            reply.put(None)
        self._events.put(None)
