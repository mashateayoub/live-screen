"""Simulated mouse input through XTEST."""

import math
import time
from collections.abc import Callable

from Xlib import X, display
from Xlib.ext import xtest

STEP = 1 / 120
BUTTONS = {"left": 1, "middle": 2, "right": 3}
Check = Callable[[], None]


def ease(t: float) -> float:
    """Start and finish gently."""
    return t * t * (3 - 2 * t)


def glide_time(distance: float) -> float:
    return min(0.45, 0.08 + distance / 4000)


class Control:
    """Use from one action at a time, with the check from Guard.action()."""

    def __init__(self, bounds: tuple[int, int, int, int]):
        self._bounds = bounds  # left, top, width, height of the captured monitor
        self._d = display.Display()

    def close(self) -> None:
        self._d.close()

    def _input(self, kind: int, detail: int = 0, x: int = 0, y: int = 0) -> None:
        xtest.fake_input(self._d, kind, detail, x=x, y=y)
        self._d.sync()

    def locate(self, x: float, y: float) -> tuple[int, int]:
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            raise ValueError("x and y must be 0-1000")
        left, top, width, height = self._bounds
        return (
            left + min(width - 1, round(x * width / 1000)),
            top + min(height - 1, round(y * height / 1000)),
        )

    def move(self, x: float, y: float, check: Check) -> None:
        end_x, end_y = self.locate(x, y)
        start = self._d.screen().root.query_pointer()
        dx, dy = end_x - start.root_x, end_y - start.root_y
        duration = glide_time(math.hypot(dx, dy)) if dx or dy else 0
        began = time.monotonic()
        while (elapsed := time.monotonic() - began) < duration:
            check()
            part = ease(elapsed / duration)
            self._input(
                X.MotionNotify,
                x=start.root_x + round(dx * part),
                y=start.root_y + round(dy * part),
            )
            time.sleep(STEP)
        check()
        self._input(X.MotionNotify, x=end_x, y=end_y)

    def click(
        self, x: float, y: float, check: Check, button: str = "left", count: int = 1
    ) -> None:
        if button not in BUTTONS:
            raise ValueError("button must be left, middle or right")
        if not 1 <= count <= 3:
            raise ValueError("count must be 1-3")
        self.move(x, y, check)
        time.sleep(0.03)  # let the target react to the pointer arriving
        for _ in range(count):
            check()
            self._press(BUTTONS[button])
            time.sleep(0.04)

    def scroll(self, x: float, y: float, amount: int, check: Check) -> None:
        if not 1 <= abs(amount) <= 30:
            raise ValueError("amount must be 1-30 down, or -1 to -30 up")
        self.move(x, y, check)
        for _ in range(abs(amount)):
            check()
            self._press(5 if amount > 0 else 4)
            time.sleep(0.015)

    def _press(self, button: int) -> None:
        self._input(X.ButtonPress, button)
        self._input(X.ButtonRelease, button)
