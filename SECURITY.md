# Security policy

## Supported versions

Only the latest release receives security fixes.

## Reporting a vulnerability

**Please do not open a public issue.** Use GitHub's private reporting:
[Report a vulnerability](https://github.com/mashateayoub/live-screen/security/advisories/new).

Include the version or commit, your desktop and window manager, steps to reproduce, and what
an attacker could do. This is a small project maintained on a best-effort basis: expect a
first reply within about a week. Please allow time for a fix before disclosing.

## What we treat as a vulnerability

- The agent acting while paused, or resuming by itself.
- The agent acting or listening with no badge showing.
- A window matched by `LIVE_SCREEN_HIDE` appearing in an image, a list or a message, or
  receiving input, beyond the [documented limits](docs/guide.md#hiding-private-apps).
- Control or microphone tools working without being switched on.
- In `live-screen-talk`, Codex reaching files or tools other than live-screen.

## Known risks, by design

- **Screenshots leave your computer.** They go to your agent's model provider.
- **Control is powerful.** With it on, the agent can do what you can do with a mouse and
  keyboard, including typing into a terminal. Your agent's approval settings are the gate.
- **Prompt injection.** Text on screen, in a web page or in a message, may try to instruct the
  agent. live-screen tells the agent to treat it as untrusted, but cannot guarantee it will.
- **Speech can be misheard**, and other people or sounds near the microphone may be picked up.
- **Window hiding has limits.** It matches the current title, and does not cover
  notifications without a window-manager entry.
- **Speech models are downloaded** on first use from GitHub and Hugging Face.
