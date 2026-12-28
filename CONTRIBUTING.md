# Contributing to live-screen

Thank you for helping. This project moves a real mouse and keyboard and can record a real
microphone, so careful, tested changes matter more than large ones.

## Before you start

- **Bugs:** open a [bug report](https://github.com/mashateayoub/live-screen/issues/new/choose).
- **Features:** open an issue first, so we agree on the idea before you build it.
- **Vulnerabilities:** never in a public issue. Follow [SECURITY.md](SECURITY.md).

## Set up

You need Linux, [uv](https://docs.astral.sh/uv/) and Xvfb.

```sh
git clone https://github.com/mashateayoub/live-screen
cd live-screen
sudo apt-get install xvfb x11-xserver-utils dbus at-spi2-core python3-gi gir1.2-gtk-3.0
uv run --locked --extra voice pytest
```

Tests run on a private virtual display, never on your desktop, and use fakes for the
microphone, speech models and Codex. Without `--extra voice`, the voice tests are skipped.

Two checks use your real screen:

```sh
uv run python tests/check_server.py    # capture; everything stays on your computer
uv run python tests/try_stop.py        # try the stop control without an agent
```

## Making a change

1. Branch from `main`.
2. Write a test that fails, then make it pass.
3. Keep the change focused. Update the documentation if behaviour changes.
4. Run the whole test suite.
5. Open a pull request that says what changed, why, and how you checked it, including what
   you could **not** check.

## Ground rules

These keep users safe. A change that breaks one will not be merged.

- The agent can never resume control by itself.
- If something needed for safety or privacy is unavailable, refuse the action.
- Hidden windows must not leak through images, window lists or error messages.
- The server's standard output carries the protocol: log to standard error.
- The microphone is open only while it is being used, and the badge says so.

## License

By contributing, you agree that your contribution is licensed under the
[MIT License](LICENSE).
