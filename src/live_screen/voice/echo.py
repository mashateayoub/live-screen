"""Take our own voice out of what the microphone hears."""

import os
import subprocess


class EchoCanceller:
    """A temporary microphone and speaker with WebRTC's echo canceller between them.

    It knows what is played on its speaker, so its microphone gives only the rest: the
    person in the room, even while we are talking. None means the default device.
    """

    def __init__(self, microphone: str | None, speaker: str | None):
        name = f"live_screen_{os.getpid()}"
        self.microphone, self.speaker = f"{name}_microphone", f"{name}_speaker"
        options = [f"source_name={self.microphone}", f"sink_name={self.speaker}"]
        if microphone:
            options.append(f"source_master={microphone}")
        if speaker:
            options.append(f"sink_master={speaker}")
        self._module = _pactl("load-module", "module-echo-cancel", "aec_method=webrtc", *options)

    def close(self) -> None:
        _pactl("unload-module", self._module)


def find(kind: str, wanted: str | None) -> str | None:
    """The name of a device given by name or number. `kind` is "sources" or "sinks".

    Asked for one it doesn't know, the echo canceller would quietly use the default.
    """
    if wanted is None:
        return None
    for line in _pactl("list", "short", kind).splitlines():
        number, name = line.split("\t")[:2]
        if wanted in (number, name):
            return name
    raise RuntimeError(f"There is no {wanted!r}. To see the names: pactl list short {kind}")


def _pactl(*args: str) -> str:
    try:
        done = subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"pactl: {error}") from None
    if done.returncode:
        raise RuntimeError(done.stderr.strip() or "pactl failed")
    return done.stdout.strip()
