"""Talk to Codex about your screen, with speech handled on this computer."""

import sys


def main() -> None:
    try:
        from .talk import main as talk
    except ModuleNotFoundError as error:
        sys.exit(f"{error}. Voice needs extra packages: uv run --extra voice live-screen-talk")
    talk()
