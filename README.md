# live-screen

An MCP server that lets Codex (or any MCP agent) watch your screen and, if you allow it,
use your mouse and keyboard, with a badge that shows when it's active and a stop you
control. Linux with X11.

## Quick start

```sh
codex mcp add live-screen --env DISPLAY="$DISPLAY" -- uv run --directory ~/Projects/live-screen live-screen
```

Start a new Codex session and ask: "Use the live-screen tools and look at my screen."

To let it click and type, and to keep private apps out of view:

```sh
codex mcp add live-screen --env DISPLAY="$DISPLAY" --env LIVE_SCREEN_CONTROL=1 \
  --env LIVE_SCREEN_HIDE="1password,bank" \
  -- uv run --directory ~/Projects/live-screen live-screen
```

## What it can do

- **See:** `see_screen`, `zoom_screen`, and `list_monitors` to switch between screens
- **Act** (`LIVE_SCREEN_CONTROL=1`): `click`, `move_pointer`, `scroll`, `type_text`, `press_keys`
- **Find and open apps:** `list_windows`, `focus_window`, `open_app`
- **Named controls:** `list_controls`, `click_control` (buttons by name, not guesses)
- **Talk** (`LIVE_SCREEN_VOICE=1`): `talk` lets the agent speak to you and hear your answer,
  in your own session ([how](docs/guide.md#talking-with-the-agent-in-your-own-session))
- **Stay safe:** move the mouse or press a key to stop it; click the badge to resume;
  `LIVE_SCREEN_HIDE` paints private windows black and blocks input to them

**Every screenshot goes to your agent's model provider.** Control is off by default, and
your agent's approval settings decide whether it asks before each action.

## Speed

A four-step task takes about 16 s with Codex, of which live-screen's own work is about 2 s.
See the [latency benchmarks](docs/benchmarks.md).

**[Talk to it](docs/voice.md):** ask Codex about your screen by voice, with speech handled on
your computer.

## Full guide

**[docs/guide.md](docs/guide.md)** covers every tool and setting, the stop control, private
apps, monitors, windows and apps, troubleshooting and limits.
