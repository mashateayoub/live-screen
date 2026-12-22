# live-screen

An MCP server that lets Codex (or any MCP agent) watch and control your screen.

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

### Control (off by default)

Add `--env LIVE_SCREEN_CONTROL=1` to the command above to enable these:

| Tool | Use |
| --- | --- |
| `click` | Left, middle or right click, once or more. |
| `move_pointer` | Move without clicking, for hover menus. |
| `scroll` | Scroll up or down at a point. |
| `type_text` | Type into the focused field. A newline presses Enter. |
| `press_keys` | Press a key or shortcut, such as `ctrl+l`. |

**To stop the agent, move your mouse or press any key while it is acting.**
Between actions, press Escape. It stays paused until you click the badge in the
bottom right of the screen. Try it without an agent:
`uv run python tests/try_stop.py`. Input injected by remote desktop tools may not count
as yours.

Your agent decides whether to ask before each action, so check its approval
settings. live-screen does not add its own prompt.

## How it works

Capture runs at up to 10 fps, in memory, and keeps only the newest frame. The
version number goes up when the screen changes meaningfully; a blinking caret
does not count. Capture starts on the first request and stops after 30 idle seconds.

## Privacy

Nothing is written to disk. Each image a tool returns goes to your agent's model
provider, including anything private that is visible. A badge in the bottom right of
the screen shows when capture is on. There is no app exclusion yet.

## Limits

Tested on X11. Wayland needs a PipeWire/portal grabber. The agent sees one
monitor: the first by default. To use the second, add `--env LIVE_SCREEN_MONITOR=2`
to the setup command. Apps on other monitors are invisible to it.

## Develop

```sh
uv run pytest
uv run python tests/check_server.py   # real screen, stays on this computer
```
