"""Hand test: types into its own window until you move the mouse or press a key.

No agent or model is involved. Needs xterm.
"""

import subprocess
import time

from Xlib import X, display

from live_screen.control import Control
from live_screen.guard import PAUSED, Guard, Paused

TEXT = "The agent is typing this. Move your mouse to stop it. "
TITLE = "live-screen stop test"


def find(window, title):
    if window.get_wm_name() == title:
        return window
    for child in window.query_tree().children:
        if found := find(child, title):
            return found
    return None


def main():
    input("Press Enter, then take your hands off the mouse and keyboard. ")
    # cat discards the text, so nothing typed here can run as a command.
    app = subprocess.Popen(
        ["xterm", "-T", TITLE, "-fa", "Monospace", "-fs", "14", "-e", "cat >/dev/null"]
    )
    d = display.Display()
    guard = Guard()
    # Cover every monitor, because the window can open on any of them.
    root = d.screen().root.get_geometry()
    control = Control((0, 0, root.width, root.height))
    try:
        time.sleep(1.5)
        window = find(d.screen().root, TITLE)
        if not window:
            raise SystemExit("The test window did not open.")
        area = window.get_geometry()
        spot = d.screen().root.translate_coords(window, 0, 0)
        x = (spot.x + area.width / 2) * 1000 / root.width
        y = (spot.y + area.height / 2) * 1000 / root.height
        try:
            with guard.action() as check:
                control.click(x, y, check)
                time.sleep(0.2)
                if d.get_input_focus().focus == X.NONE:
                    raise SystemExit("The test window did not get focus.")
                for _ in range(20):
                    control.type(TEXT, check)
        except Paused:
            pass
        if guard.state != PAUSED:
            print("Not stopped: the text finished without seeing your input.")
            return
        print("STOPPED. Now click the badge in the bottom right to resume.")
        deadline = time.monotonic() + 30
        while guard.state == PAUSED and time.monotonic() < deadline:
            time.sleep(0.05)
        print("Resume failed." if guard.state == PAUSED else "RESUMED. Both work.")
    finally:
        app.terminate()
        control.close()
        guard.close()


if __name__ == "__main__":
    main()
