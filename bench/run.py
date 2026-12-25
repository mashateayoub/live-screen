"""Time look, click and type on a test window, on a private virtual display.

    uv run python bench/run.py --agent none   # the tools alone, no model
    uv run python bench/run.py --agent codex  # a real agent (uses your plan)
    uv run python bench/run.py --agent claude

Needs Xvfb and the system python3 with GTK. Never touches your real screen.
"""

import argparse
import asyncio
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import mss
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
TEXT = "ping 123"
# Where the field and button sit on the 1280x800 screen, in 0-1000 coordinates.
FIELD = {"x": 500, "y": 421}
BUTTON = {"x": 500, "y": 494}
PROMPT = (
    "A small window on the screen has a text field and a Send button. Using only the "
    f"live-screen tools see_screen, click and type_text: click the field, type '{TEXT}', "
    "click Send. Then reply with the single word done."
)
QUESTION = "What does the small window on the screen ask me to do? Answer in one short sentence."
TOOLS = ["see_screen", "click", "type_text"]


def start_xvfb() -> tuple[subprocess.Popen, str]:
    read, write = os.pipe()
    server = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write), "-screen", "0", "1280x800x24", "-noreset"],
        pass_fds=[write],
        stderr=subprocess.DEVNULL,
    )
    os.close(write)
    with os.fdopen(read) as pipe:
        number = pipe.readline().strip()
    if not number:
        sys.exit("Xvfb did not start")
    return server, f":{number}"


def server_env(display: str, timing: Path) -> dict[str, str]:
    return {
        "DISPLAY": display,
        "LIVE_SCREEN_CONTROL": "1",
        "LIVE_SCREEN_TIMING": str(timing),
    }


async def run_tools(display: str, timing: Path) -> float:
    """The same task, scripted. Returns seconds from the first call to the last."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from live_screen.server import main; main()"],
        env=get_default_environment() | server_env(display, timing),
    )
    with open(os.environ.get("BENCH_SERVER_LOG", os.devnull), "a") as quiet:
        async with stdio_client(params, quiet) as streams, ClientSession(*streams) as session:
            await session.initialize()
            began = time.perf_counter()
            for name, args in (
                ("see_screen", {}),
                ("click", FIELD),
                ("type_text", {"text": TEXT}),
                ("click", BUTTON),
            ):
                result = await session.call_tool(name, args)
                if result.isError:
                    sys.exit(f"{name} failed: {result.content[0].text}")
            return time.perf_counter() - began


def agent_command(
    agent: str, model: str | None, effort: str | None, env: dict[str, str], prompt: str = PROMPT,
    image: Path | None = None,
) -> list[str]:
    server = [sys.executable, "-c", "from live_screen.server import main; main()"]
    if agent == "codex":
        # --ignore-user-config: the only live-screen server is the one on the virtual display.
        command = [
            "codex", "exec", "--json", "--ephemeral", "--ignore-user-config",
            "--skip-git-repo-check", "--sandbox", "read-only",
        ]  # fmt: skip
        settings = {
            "mcp_servers.live-screen.command": server[0],
            "mcp_servers.live-screen.args": server[1:],
            "mcp_servers.live-screen.default_tools_approval_mode": "approve",
            **{f"mcp_servers.live-screen.env.{k}": v for k, v in env.items()},
        }
        if effort:
            settings["model_reasoning_effort"] = effort
        for key, value in settings.items():
            command += ["-c", f"{key}={json.dumps(value)}"]
        if model:
            command += ["--model", model]
        if image:
            command.append(f"--image={image}")
        return [*command, prompt]
    config = {"mcpServers": {"live-screen": {"command": server[0], "args": server[1:], "env": env}}}
    command = [
        "claude", "-p", prompt, "--output-format", "stream-json", "--verbose",
        "--strict-mcp-config", "--mcp-config", json.dumps(config),
        "--allowedTools", ",".join(f"mcp__live-screen__{t}" for t in TOOLS),
    ]  # fmt: skip
    return command + (["--model", model] if model else [])


def run_agent(
    agent: str, model: str | None, effort: str | None, display: str, timing: Path, work: Path,
    prompt: str = PROMPT, image: Path | None = None,
) -> float:
    """Returns seconds the agent spent on the task, without the program's start-up."""
    command = agent_command(agent, model, effort, server_env(display, timing), prompt, image)
    starts, ends = {"turn.started", "system"}, {"turn.completed", "result"}
    began = ended = None
    process = subprocess.Popen(
        command, cwd=work, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )  # fmt: skip
    for line in process.stdout:
        now = time.perf_counter()
        if os.environ.get("BENCH_DEBUG"):
            print(line[:300].rstrip(), file=sys.stderr)
        try:
            kind = json.loads(line).get("type")
        except (json.JSONDecodeError, AttributeError):
            continue
        if kind in starts and began is None:
            began = now
        elif kind in ends:
            ended = now
    process.wait(timeout=30)
    if began is None or ended is None:
        sys.exit(f"{agent} did not finish a turn (exit {process.returncode})")
    return ended - began


def screenshot(display: str, path: Path) -> Path:
    """What see_screen would have shown, saved to send along with the question."""
    with mss.MSS(display=display) as session:
        shot = session.grab(session.monitors[1])
    Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX").save(path, quality=80)
    return path


def split(timing: Path, total: float) -> dict[str, float]:
    spans = [json.loads(line) for line in timing.read_text().splitlines()] if timing.exists() else []
    seconds = lambda name: sum(s["ms"] for s in spans if s["name"] == name) / 1000  # noqa: E731
    return {
        "total": total,
        "capture": seconds("capture"),
        "action": seconds("action"),
        "settle": seconds("settle"),
        "model": max(0.0, total - seconds("tool")),
        "calls": sum(s["name"] == "tool" for s in spans),
    }


def report(agent: str, rows: list[dict]) -> str:
    parts = ["total", "model", "capture", "action", "settle"]
    lines = [
        f"### {agent}: {len(rows)} runs, {sum(r['ok'] for r in rows)} succeeded",
        "",
        "| seconds | " + " | ".join(parts) + " | tool calls |",
        "| --- |" + " --- |" * (len(parts) + 1),
    ]
    for label, pick in (("median", statistics.median), ("slowest", max), ("fastest", min)):
        values = [f"{pick(r[p] for r in rows):.2f}" for p in parts]
        lines.append(f"| {label} | " + " | ".join(values) + f" | {pick(r['calls'] for r in rows):g} |")
    if agent.startswith("tools only"):
        lines.append("\n`model` here is only the gap between calls: there is no model.")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", choices=["none", "codex", "claude"], default="none")
    parser.add_argument("--model")
    parser.add_argument("--effort", help="codex reasoning effort, such as low")
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--ask", action="store_true", help="time one question instead of the task")
    parser.add_argument(
        "--attach", action="store_true", help="with --ask, send the screenshot (codex only)"
    )
    args = parser.parse_args()
    if args.attach and not (args.ask and args.agent == "codex"):
        parser.error("--attach needs --ask and --agent codex")

    xvfb, display = start_xvfb()
    rows = []
    try:
        for number in range(1, args.runs + 1):
            with tempfile.TemporaryDirectory() as folder:
                work = Path(folder)
                timing, sent = work / "timing.jsonl", work / "sent"
                window = subprocess.Popen(
                    ["/usr/bin/python3", str(ROOT / "bench" / "window.py"), str(sent)],
                    env=os.environ | {"DISPLAY": display, "NO_AT_BRIDGE": "1"},
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                )  # fmt: skip
                try:
                    if window.stdout.readline().strip() != "ready":
                        sys.exit("The test window did not open (is PyGObject installed?)")
                    time.sleep(0.5)
                    if args.agent == "none":
                        total = asyncio.run(run_tools(display, timing))
                    else:
                        total = run_agent(
                            args.agent, args.model, args.effort, display, timing, work,
                            QUESTION if args.ask else PROMPT,
                            screenshot(display, work / "screen.jpg") if args.attach else None,
                        )
                    time.sleep(0.3)
                    ok = sent.exists() and sent.read_text() == TEXT
                finally:
                    window.terminate()
                    window.wait()
                row = split(timing, total)
                if args.ask:  # an answer given without seeing the screen doesn't count
                    ok = args.attach or row["calls"] > 0
                rows.append(row | {"ok": ok})
                print(f"run {number}: {total:.2f}s {'ok' if ok else 'FAILED'}", file=sys.stderr)
    finally:
        xvfb.terminate()
        xvfb.wait()
    name = "tools only" if args.agent == "none" else args.agent
    settings = " ".join(x for x in (args.model, args.effort) if x)
    print(report(f"{name} ({settings})" if settings else name, rows))


if __name__ == "__main__":
    main()
