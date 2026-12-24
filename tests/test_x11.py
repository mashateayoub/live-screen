import os
import time

import pytest

from live_screen.privacy import Privacy, private_grabber
from live_screen.screen import LiveScreen, mss_grabber


def test_captures_the_x11_display(x11):
    root = x11.screen().root
    window = root.create_window(
        100, 100, 400, 300, 0, x11.screen().root_depth,
        background_pixel=0xFF0000, override_redirect=True,
    )  # fmt: skip
    window.map()
    x11.sync()
    frame = LiveScreen().read()
    assert frame.image.size == (1280, 800)
    assert frame.image.getpixel((200, 200)) == (255, 0, 0)
    assert frame.image.getpixel((50, 50)) == (0, 0, 0)
    window.destroy()
    x11.sync()


@pytest.mark.parametrize("hide", [[], ["banking"]])
def test_restarting_capture_leaves_no_connections_behind(x11, hide):
    """X servers only allow so many clients (#26)."""

    def open_files():
        return len(os.listdir("/proc/self/fd"))

    build = private_grabber(mss_grabber, Privacy(hide), lambda: (0, 0))
    live = LiveScreen(build, idle=0.05)

    def cycle():
        live.read()
        deadline = time.monotonic() + 5
        while live.running:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        time.sleep(0.05)  # the thread closes just after it stops

    cycle()
    before = open_files()
    for _ in range(5):
        cycle()
    assert open_files() <= before
