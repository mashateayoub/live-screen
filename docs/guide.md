# live-screen user guide

live-screen is an [MCP](https://modelcontextprotocol.io) server that lets an AI agent such as
Codex see your screen and, if you allow it, use your mouse and keyboard. You watch it
work on your own desktop, and you can stop it at any time.

- [Requirements](#requirements)
- [Install](#install)
- [Settings](#settings)
- [Tools](#tools)
- [Stopping the agent](#stopping-the-agent)
- [Privacy and private apps](#privacy-and-private-apps)
- [Monitors](#monitors)
- [Windows and apps](#windows-and-apps)
- [How it works](#how-it-works)
- [Troubleshooting](#troubleshooting)
- [Limits](#limits)
- [Develop](#develop)

## Requirements

- Linux with **X11** (tested on XFCE with two monitors). Wayland is not supported yet.
- [uv](https://docs.astral.sh/uv/) and Python 3.12.
- An MCP-capable agent. These instructions use Codex.

## Install

```sh
git clone https://github.com/mashateayoub/live-screen ~/Projects/live-screen
codex mcp add live-screen --env DISPLAY="$DISPLAY" -- uv run --directory ~/Projects/live-screen live-screen
```

`--env DISPLAY` is required: Codex does not pass it to MCP servers by default.

That gives the agent **view-only** access. To let it also use the mouse and keyboard:

```sh
codex mcp remove live-screen
codex mcp add live-screen \
  --env DISPLAY="$DISPLAY" \
  --env LIVE_SCREEN_CONTROL=1 \
  --env LIVE_SCREEN_HIDE="1password,bitwarden,bank" \
  -- uv run --directory ~/Projects/live-screen live-screen
```

Start a **new** Codex session after any change: running sessions keep the tools they
started with. Then try: "Use the live-screen tools. Look at my screen and describe it."

Before giving an agent control, try the stop control yourself:
`cd ~/Projects/live-screen && uv run python tests/try_stop.py`

## Talking with the agent in your own session

With the `talk` tool, an ordinary session on your project can speak to you and hear your
answer, so you can check something together. The session keeps its context and tools.

```sh
codex mcp remove live-screen
codex mcp add live-screen \
  --env DISPLAY="$DISPLAY" \
  --env LIVE_SCREEN_CONTROL=1 \
  --env LIVE_SCREEN_VOICE=1 \
  -- uv run --directory ~/Projects/live-screen --extra voice live-screen
```

Keep any other `--env` settings you had, such as `LIVE_SCREEN_HIDE`. The first talk loads
the speech models, so give the tool more than Codex's usual 60 seconds by adding this line
under `[mcp_servers.live-screen]` in `~/.codex/config.toml`:

```toml
tool_timeout_sec = 120
```

Then, in a new session: "Check the login page with me. Talk to me about it."

- It speaks, then listens. The badge reads **Agent is listening to you** while the
  microphone is open, and it is open only then.
- You can talk over it. On speakers the first word you say over it is often misheard;
  `--env LIVE_SCREEN_HEADPHONES=1` with headphones avoids that.
- It can only hear you while it is calling `talk`. To stop it, say so, or press Esc.
- Speech is handled on your computer. The words it heard go to the agent like anything
  you type, and that session can edit your project: check what it understood before
  agreeing to anything that is hard to undo.
- Codex may ask you to approve the tool the first time.

It needs what [voice](voice.md) needs. Other settings:

| Setting | Default | What it does |
| --- | --- | --- |
| `LIVE_SCREEN_LIVE_TEXT` | off | Languages you speak, such as `en,fr`: shows your words above the badge while you speak. Needs a [one-time build](voice.md#live-text). |
| `LIVE_SCREEN_HEARING` | `parakeet` | Speech model. `base.en` needs less memory but makes more mistakes. |
| `LIVE_SCREEN_SPOKEN_VOICE` | `af_heart` | A Kokoro voice. |
| `LIVE_SCREEN_HEADPHONES` | off | `1` uses the microphone as it is. |
| `LIVE_SCREEN_MICROPHONE`, `LIVE_SCREEN_SPEAKER` | your defaults | PulseAudio names. |

The first use downloads about 1 GB of speech models. That can take longer than the agent
waits, so run `uv run --extra voice live-screen-talk --hear-only` once first, and stop it with
Ctrl+C when it says it is listening. For live text, add `--live-text en,fr` to that command.

## Settings

Set these with `--env NAME=value` on `codex mcp add`.

| Setting | Default | What it does |
| --- | --- | --- |
| `DISPLAY` | none | Required. Which screen to use. Pass `"$DISPLAY"`. |
| `LIVE_SCREEN_CONTROL` | off | `1` turns on the mouse, keyboard, window and app tools. |
| `LIVE_SCREEN_VOICE` | off | `1` adds the [`talk` tool](#talking-with-the-agent-in-your-own-session). |
| `LIVE_SCREEN_MONITOR` | `1` | Which monitor the agent starts on: `1` is the first, `2` the second. |
| `LIVE_SCREEN_HIDE` | none | Comma-separated words. Windows whose app name or title contains one are hidden. See [private apps](#privacy-and-private-apps). |

## Tools

All coordinates are **0 to 1000** across and down the monitor the agent sees, from the
top left, so they don't depend on resolution. `x=500, y=500` is the centre.

### Looking (always on)

| Tool | Arguments | What it does |
| --- | --- | --- |
| `see_screen` | `since`, `timeout`, `monitor` | Returns the current screen and a version number. Pass the last version as `since` to wait until something changes, up to `timeout` seconds (1-30). Pass `monitor` to [switch screens](#monitors). |
| `list_monitors` | none | Lists your monitors and which one is being watched. |
| `zoom_screen` | `x`, `y`, `width`, `height` | Shows part of the screen at full resolution, for small text. |

### Acting (needs `LIVE_SCREEN_CONTROL=1`)

Every action returns the screen afterwards, with either "The screen changed." or
"No visible change. Do not assume it worked."

| Tool | Arguments | What it does |
| --- | --- | --- |
| `click` | `x`, `y`, `button`, `count` | Glides the pointer there and clicks. Button is `left`, `middle` or `right`; `count` 1-3 (2 is a double-click). |
| `move_pointer` | `x`, `y` | Moves without clicking, for hover menus. |
| `scroll` | `x`, `y`, `amount` | Scrolls at a point. Positive scrolls down, negative up, 1-30 notches. |
| `type_text` | `text` | Types into whatever has focus, up to 2000 characters. A newline presses Enter. Works with accents, other alphabets and emoji. Refuses control characters. |
| `press_keys` | `keys` | Presses one key or shortcut joined with `+`, such as `enter`, `ctrl+l`, `ctrl+shift+t`, `alt+f4` or `super`. |
| `list_windows` | none | Lists open windows, including minimized ones, with app, title, state and, with several monitors, which one each is on. |
| `focus_window` | `name` | Brings a window forward and restores it if minimized. Matches part of the app or title. |
| `open_app` | `name` | Starts an installed app by name and waits for its window. |
| `list_controls` | none | Lists the buttons, fields and menu items of the focused window by name, as ids like `c3`. |
| `click_control` | `id`, `button` | Clicks a control from the latest `list_controls`. Refused if the window changed since. |

Key names for `press_keys`: `enter`, `esc`, `tab`, `space`, `backspace`, `delete`,
`insert`, `home`, `end`, `pageup`, `pagedown`, `up`, `down`, `left`, `right`, `plus`,
`f1`-`f12`, or a single character. Modifiers: `ctrl`, `shift`, `alt`, `super`
(`win`, `cmd` and `meta` also mean Super).

live-screen has no approval prompt of its own. **Whether you are asked before each
click or keystroke is decided by your agent's approval settings**, so check them.

## Stopping the agent

A small badge in the bottom right of the monitor the agent sees shows its state:

| Badge | Meaning |
| --- | --- |
| Agent can see your screen (blue) | Capture is on. |
| Agent in control. Move the mouse to stop (red) | It is clicking or typing right now. |
| Agent paused. Click here to resume (grey) | You stopped it. |

**To stop it, move your mouse or press any key while it is acting.** Between actions,
press Escape. It stays paused, and every action is refused with a message telling the
agent to wait for you, until you **click the badge**.

- Only input from physical devices counts as you. The agent's own simulated input does not.
- Input injected by remote-desktop tools may not count as yours.
- If the stop monitor can't run, actions are refused instead of going ahead unprotected.
- While you hold a modifier key (Ctrl, Alt, Shift or Super), typing is refused.

## Privacy and private apps

- Nothing is written to disk. Frames are kept in memory, newest only.
- **Every image a tool returns goes to your agent's model provider**, including anything
  private that is on screen. Close what you don't want shared.
- Capture runs only while the agent is using the tools and stops 30 seconds after its
  last request. The badge shows when it is on.

### Hiding private apps

Set `LIVE_SCREEN_HIDE` to words that match the app name or window title (any case), for
example `LIVE_SCREEN_HIDE="1password,bitwarden,bank"`.

For every matching window:

- It is painted **black** in every image, before the image is stored or sent. While it is
  moving, live-screen waits for it to stop, and if it doesn't within a second, or the window
  list can't be read, the whole frame is black.
- The agent cannot click or scroll on it, type or press keys while it has focus, bring it
  forward, or start the app. The refusal tells it not to try another way.
- If the window manager doesn't provide a window list or say which window has focus,
  private mode fails closed: images go black and input is refused, instead of guessing.
- The pointer can't be moved across a hidden window on its way somewhere else, and
  typing stops if a hidden app takes focus partway through.
- `list_windows` only reports how many private windows exist, and error messages never
  list their names.

Limits:

- A browser tab is matched by its **current title**, so "bank" hides a bank tab only while
  it is the active tab. To be safe, hide the whole browser.
- A window's whole rectangle is covered, so anything on top of it is black too.
- Notifications and pop-ups that have no window-manager entry are not covered.

## Monitors

The agent watches **one monitor at a time**, starting on the first
(`LIVE_SCREEN_MONITOR=1`). It can move to another while it runs:

1. `list_monitors` to see the size and position of each, and which one is current.
2. `see_screen` with `monitor=2` to switch.

After a switch, everything follows: what it sees, the 0 to 1000 coordinates, its mouse
input and the badge. It stays there until it switches again. Ask it to "look at my other
screen" if it doesn't think to.

With more than one monitor, every picture says which one it shows, and the window list
says which monitor each window is on.

If you resize or rearrange monitors, the picture follows, and an action aimed at the old
picture is refused until the agent looks again.

It can see any of your monitors this way, so to keep something from it use
`LIVE_SCREEN_HIDE` rather than relying on which monitor it is on.

## Windows and apps

A screenshot cannot show a minimized window or one that isn't running, so the agent has
tools for that:

1. `list_windows` to see what is open.
2. `focus_window "brave"` if it is open, even minimized or hidden behind others.
3. `open_app "brave"` if it isn't.

`open_app` starts only installed apps, from their desktop entries (the same list as your
app menu). It never runs arbitrary commands, skips hidden entries and apps that need a
terminal, and returns an error listing the options if the name matches several apps (use
the exact name, such as "Google Chrome").

## Named controls

Guessing coordinates is fragile. For apps that share their controls with the desktop's
accessibility service (most GTK and Qt apps, such as gedit, Calculator and Settings),
the agent can instead:

1. `list_controls` to get lines like `c3  push button  'Save'  (x=195, y=146)`.
2. `click_control "c3"` to press it.

`click_control` still moves the real pointer and clicks, so the stop control, the badge
and private-app hiding all apply. Ids belong to the latest list. If the control is gone,
renamed or has moved, or another program has focus, the click is refused and the agent is
told to list again. Nothing is clicked on a guess.

Apps that don't share controls, such as many Electron apps and browsers' web pages, return
a message saying so, and the agent uses `see_screen` and coordinates as before. Qt apps
need `QT_ACCESSIBILITY=1`; if a GTK app shows nothing, check Settings → Accessibility.

## How it works

Capture uses `mss` on X11, up to 10 frames per second. The version number goes up only
when the screen changes meaningfully; a blinking caret doesn't count. Images are sent as
JPEG, 1280 pixels wide (1600 for zoom).

Mouse and keyboard input is simulated with the X11 XTEST extension, with the pointer
easing to its target. The stop control listens to raw input events from every device
except XTEST. Windows and apps are handled through the window manager (EWMH) and desktop
entries.

## Troubleshooting

| What you see | Why, and what to do |
| --- | --- |
| The agent says it has no screen tools | Start a **new** session, and check `codex mcp list` shows `live-screen` as enabled. |
| `Can't open display` or no `DISPLAY` | Re-add with `--env DISPLAY="$DISPLAY"`. |
| "The user took control" | You moved the mouse or pressed a key. Click the badge to resume. |
| It sees the wrong screen, or can't find an app | Ask it to look at your other monitor, or set `LIVE_SCREEN_MONITOR=2` to start there. |
| "No visible change" after an action | The action may not have worked. It should look again before continuing. |
| "That app is private" | The app matches `LIVE_SCREEN_HIDE`. Remove the word to allow it. |
| It tries random shortcuts to open an app | Make sure control is enabled and the session is new, so it has `open_app` and `focus_window`. |
| It can't click, type or move | Control is off. Add `LIVE_SCREEN_CONTROL=1`. |

## Limits

- X11 only. Wayland would need a PipeWire/portal capture, which isn't built.
- One monitor at a time; the agent switches between them.
- Named controls work only in apps that share them; elsewhere it clicks by coordinates.
- Tested on XFCE. Other window managers should work but are untested, especially
  restoring minimized windows.
- Tests run on a virtual display. GitHub's automatic tests haven't run yet
  (account billing).

## Develop

```sh
uv run pytest                          # needs xvfb installed
uv run python tests/check_server.py    # real screen, stays on this computer
uv run python tests/try_stop.py        # try the stop control without an agent
```

Planned work is tracked in the repository's
[milestones](https://github.com/mashateayoub/live-screen/milestones): safer control,
reliable actions (named controls, measured latency, switching monitors), and
[live voice](voice.md). See [CONTRIBUTING](../CONTRIBUTING.md) to take part.
