<h1 align="center">live-screen</h1>

<p align="center">
  <strong>Let your coding agent see your screen, use your mouse and keyboard, and talk with you,<br>
  while you watch and can stop it at any moment.</strong>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue.svg"></a>
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-blue.svg">
  <img alt="Platform: Linux X11" src="https://img.shields.io/badge/platform-Linux%20%28X11%29-lightgrey.svg">
  <img alt="Protocol: MCP" src="https://img.shields.io/badge/protocol-MCP-6f42c1.svg">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#features">Features</a> ·
  <a href="#voice">Voice</a> ·
  <a href="#safety-and-privacy">Safety</a> ·
  <a href="#documentation">Documentation</a> ·
  <a href="CONTRIBUTING.md">Contributing</a>
</p>

---

live-screen is a [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server for
Linux desktops. It gives an agent such as [Codex](https://github.com/openai/codex) eyes and,
only if you allow it, hands: it can look at what you see, operate your apps, and speak with
you about them, all inside the session you are already working in.

## Features

| | What the agent can do | Tools |
| --- | --- | --- |
| **See** | View any monitor and zoom in on small text | `see_screen`, `zoom_screen`, `list_monitors` |
| **Act** | Click, scroll and type with a visible, smooth pointer | `click`, `move_pointer`, `scroll`, `type_text`, `press_keys` |
| **Navigate** | Find, restore and open applications | `list_windows`, `focus_window`, `open_app` |
| **Target** | Press buttons by name instead of guessing coordinates | `list_controls`, `click_control` |
| **Talk** | Speak to you and hear your answer | `talk` |

Seeing is always on. Acting and navigating need `LIVE_SCREEN_CONTROL=1`; talking needs
`LIVE_SCREEN_VOICE=1`.

## Requirements

- Linux with an **X11** session (tested on XFCE with two monitors). Wayland is not supported.
- [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer.
- An MCP-capable agent. Codex is the tested one.
- For voice: a microphone, speakers or headphones, and the `pulseaudio-utils` and
  `pipewire-bin` packages.

## Quick start

**1. Get the code**

```sh
git clone https://github.com/mashateayoub/live-screen ~/Projects/live-screen
```

**2. Add it to Codex** (view only)

```sh
codex mcp add live-screen --env DISPLAY="$DISPLAY" \
  -- uv run --directory ~/Projects/live-screen live-screen
```

**3. Start a new session** and ask:

> Use the live-screen tools and look at my screen.

### Allow control

Let the agent click and type, and keep private apps out of its view:

```sh
codex mcp remove live-screen
codex mcp add live-screen \
  --env DISPLAY="$DISPLAY" \
  --env LIVE_SCREEN_CONTROL=1 \
  --env LIVE_SCREEN_HIDE="1password,bitwarden,bank" \
  -- uv run --directory ~/Projects/live-screen live-screen
```

Before giving an agent control, try the stop control yourself:

```sh
cd ~/Projects/live-screen && uv run python tests/try_stop.py
```

### Other MCP clients

Any client that starts stdio servers can run live-screen with this command and environment.
Only Codex has been tested.

```json
{
  "command": "uv",
  "args": ["run", "--directory", "/path/to/live-screen", "live-screen"],
  "env": { "DISPLAY": ":0" }
}
```

## Voice

Speech is recognised and generated **on your computer**. It understands English, French and
other European languages, and speaks English. Only the recognised text is sent to the agent. There are two ways to use it.

**In your own session**, with the `talk` tool, so the agent keeps your project's context:

```sh
codex mcp remove live-screen
codex mcp add live-screen \
  --env DISPLAY="$DISPLAY" \
  --env LIVE_SCREEN_CONTROL=1 \
  --env LIVE_SCREEN_VOICE=1 \
  -- uv run --directory ~/Projects/live-screen --extra voice live-screen
```

Add `tool_timeout_sec = 120` under `[mcp_servers.live-screen]` in `~/.codex/config.toml`,
then say: *"Check this page with me. Talk to me about it."*
[Full instructions](docs/guide.md#talking-with-the-agent-in-your-own-session).

**As a separate voice conversation** about your screen, which you can interrupt at any time:

```sh
cd ~/Projects/live-screen && uv run --extra voice live-screen-talk
```

It can also [show your words while you speak](docs/voice.md#live-text). See the
[voice guide](docs/voice.md). The first run downloads about 1 GB of speech models.

## Safety and privacy

- **You can see it.** A badge shows when the agent is watching, in control, or listening.
- **You can stop it.** Move the mouse or press a key while it acts; it stays paused until you
  click the badge. The agent cannot resume itself.
- **You choose what it sees.** `LIVE_SCREEN_HIDE` paints matching windows black and blocks
  input to them.
- **Control is opt-in.** Without it the agent can only look.
- **Nothing is written to disk.** Frames are held in memory only.

> [!WARNING]
> Every image a tool returns goes to your agent's model provider. With control on, the agent
> can do anything you can do with a mouse and keyboard, and live-screen has no approval prompt
> of its own: your agent's approval settings decide. Text on screen is untrusted and could try
> to instruct the agent. Read [SECURITY.md](SECURITY.md) and the
> [limits of window hiding](docs/guide.md#hiding-private-apps).

## Performance

A four-step task takes about 16 s with Codex, of which live-screen's own work is about 2 s.
Method and results: [latency benchmarks](docs/benchmarks.md).

## Documentation

| Document | Contents |
| --- | --- |
| [User guide](docs/guide.md) | Every tool and setting, stop control, private apps, monitors, troubleshooting |
| [Voice](docs/voice.md) | The voice conversation, how it is built, and measurements |
| [Benchmarks](docs/benchmarks.md) | Latency, and how to reproduce it |
| [Changelog](CHANGELOG.md) | What changed in each release |
| [Contributing](CONTRIBUTING.md) | Set up, test, and send changes |
| [Security](SECURITY.md) | What to expect, and how to report a vulnerability |

## Project status

live-screen is young (0.x): expect changes between releases. It is tested on one desktop
setup, on X11 only. Reports from other window managers and distributions are welcome.

## Contributing

Bug reports, ideas and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md),
and please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

Released under the [MIT License](LICENSE).

The optional `voice` extra installs third-party components under their own licenses, among them
[espeak-ng](https://github.com/espeak-ng/espeak-ng), which is GPL-3.0. Check them before
redistributing a bundle that includes it. `python-xlib` is LGPL.

Speech is recognised with NVIDIA's
[Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3), licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), in an
[ONNX conversion](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx). Live text uses
Telegram's [TinyASR](https://github.com/dkaraush/tinyasr) (Apache 2.0), an idea taken from
[Hush](https://github.com/GuigsEvt/hush).
