# live-screen

An MCP server that lets Codex (or any MCP agent) watch your screen.

## Add it to Codex

```sh
codex mcp add live-screen --env DISPLAY="$DISPLAY" -- uv run --directory ~/Projects/live-screen live-screen
```

`--env DISPLAY` is required: Codex does not pass it to MCP servers by default.
Start a new Codex session, then ask "look at my screen and tell me what's wrong".
Remove it with `codex mcp remove live-screen`.

## Tools

| Tool | Use |
| --- | --- |
| `see_screen` | Get the current screen. Pass the last version as `since` to wait for a change. |
| `zoom_screen` | View part of the screen at full resolution to read small text. |

## How it works

Capture runs at up to 10 fps, in memory, and keeps only the newest frame. The
version number goes up when the screen changes meaningfully; a blinking caret
does not count. Capture starts on the first request and stops after 30 idle seconds.

## Privacy

Nothing is written to disk. Each image a tool returns goes to your agent's model
provider, including anything private that is visible. A badge in the bottom right of
the screen shows when capture is on. There is no app exclusion yet.

## Limits

Tested on X11. Wayland needs a PipeWire/portal grabber. One monitor at a time:
set `LIVE_SCREEN_MONITOR` (default `1`).

## Develop

```sh
uv run pytest
uv run python tests/check_server.py   # real screen, stays on this computer
```
