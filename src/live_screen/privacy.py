"""Keep chosen apps out of what the agent sees and does."""

import contextlib
import os
import time
from collections.abc import Callable

from PIL import Image, ImageDraw
from Xlib import X, Xatom, display

from live_screen import windows

Rect = tuple[int, int, int, int]  # left, top, right, bottom in screen pixels
STILL = 0.15  # seconds a hidden window must have stayed put
PATIENCE = 1.0  # seconds to wait for that before blanking the picture


class Private(PermissionError):
    """An action was aimed at an app the user chose to hide."""


class Privacy:
    """Windows whose app name or title contains one of the patterns are hidden."""

    def __init__(self, patterns: list[str]):
        self.patterns = [p.strip().lower() for p in patterns if p.strip()]

    @classmethod
    def from_env(cls) -> "Privacy":
        return cls(os.environ.get("LIVE_SCREEN_HIDE", "").split(","))

    def __bool__(self) -> bool:
        return bool(self.patterns)

    def hides(self, *names: str) -> bool:
        text = [n.lower() for n in names]
        return any(p in t for p in self.patterns for t in text)

    def hides_window(self, window: windows.Window) -> bool:
        return self.hides(window.app, window.title)

    def rects(self, d: display.Display) -> list[Rect]:
        """Where hidden windows are on screen now, frames included, ignoring none of them."""
        if not self:
            return []
        root = d.screen().root
        atom = d.intern_atom
        desk = root.get_full_property(atom("_NET_CURRENT_DESKTOP"), Xatom.CARDINAL)
        now = desk.value[0] if desk else 0
        found = []
        for window in windows.list_windows(d):
            if window.minimized or not self.hides_window(window):
                continue
            try:
                handle = d.create_resource_object("window", window.id)
                where = handle.get_full_property(atom("_NET_WM_DESKTOP"), Xatom.CARDINAL)
                if where and where.value[0] not in (now, 0xFFFFFFFF):
                    continue  # on another workspace, so not on screen
                size = handle.get_geometry()
                origin = root.translate_coords(handle, 0, 0)
                edges = handle.get_full_property(atom("_NET_FRAME_EXTENTS"), Xatom.CARDINAL)
            except Exception:
                continue  # closed while we looked
            left, right, top, bottom = edges.value[:4] if edges else (0, 0, 0, 0)
            found.append(
                (
                    origin.x - left,
                    origin.y - top,
                    origin.x + size.width + right,
                    origin.y + size.height + bottom,
                )
            )
        return found

    def active_hidden(self, d: display.Display) -> bool:
        if not self:
            return False
        active = d.screen().root.get_full_property(
            d.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType
        )
        if active is None:
            raise RuntimeError("The window manager doesn't say which window has focus.")
        if not active.value[0]:
            return False  # nothing has focus
        window = windows.describe_window(d, active.value[0])
        return bool(window) and self.hides_window(window)

    def crosses(self, d: display.Display, start: tuple[int, int], end: tuple[int, int]) -> bool:
        """Would a straight pointer path from start to end touch a hidden window?"""
        for left, top, right, bottom in self.rects(d):
            if left <= start[0] < right and top <= start[1] < bottom:
                inside = left <= end[0] < right and top <= end[1] < bottom
                if inside:
                    return True  # moving within it; leaving it is allowed
            elif _touches(start, end, (left, top, right, bottom)):
                return True
        return False

    def covers(self, d: display.Display, x: int, y: int) -> bool:
        return any(l <= x < r and t <= y < b for l, t, r, b in self.rects(d))


def blackout(image: Image.Image, origin: tuple[int, int], rects: list[Rect]) -> None:
    draw = ImageDraw.Draw(image)
    for left, top, right, bottom in rects:
        draw.rectangle(
            (left - origin[0], top - origin[1], right - origin[0] - 1, bottom - origin[1] - 1),
            fill=(0, 0, 0),
        )


def _touches(start: tuple[int, int], end: tuple[int, int], rect: Rect) -> bool:
    """Liang-Barsky: does the segment pass through the rectangle?"""
    left, top, right, bottom = rect
    (x0, y0), (x1, y1) = start, end
    dx, dy = x1 - x0, y1 - y0
    low, high = 0.0, 1.0
    for move, distance in (
        (-dx, x0 - left), (dx, right - 1 - x0), (-dy, y0 - top), (dy, bottom - 1 - y0)
    ):  # fmt: skip
        if move == 0:
            if distance < 0:
                return False
        else:
            t = distance / move
            if move < 0:
                low = max(low, t)
            else:
                high = min(high, t)
            if low > high:
                return False
    return True


def without(
    grab: Callable[[], Image.Image],
    areas: Callable[[], list[Rect]],
    origin: tuple[int, int],
) -> Callable[[], Image.Image]:
    """Black out what we show the user but not the agent."""

    def covered() -> Image.Image:
        before = areas()
        image = grab()
        blackout(image, origin, [*before, *areas()])
        return image

    covered.close = getattr(grab, "close", lambda: None)
    return covered


def private_grabber(
    make_grabber: Callable[[], Callable[[], Image.Image]],
    privacy: Privacy,
    origin: Callable[[], tuple[int, int]],
) -> Callable[[], Callable[[], Image.Image]]:
    """Black out hidden windows in every frame, before it is stored or sent anywhere.

    While a hidden window is moving it could be drawn anywhere between two positions,
    and the desktop may draw it late. So a picture only counts if hidden windows stayed
    where they were during it and for a moment before. If they won't keep still, or the
    window list can't be read, the whole frame is blanked rather than risk showing one.
    """
    if not privacy:
        return make_grabber

    def build() -> Callable[[], Image.Image]:
        grab = make_grabber()
        d = None

        def close() -> None:
            for release in (d and d.close, getattr(grab, "close", None)):
                if release:
                    with contextlib.suppress(Exception):  # the display may be gone
                        release()

        try:
            d = display.Display()  # used only on the capture thread
            left, top = origin()
        except Exception:
            close()
            raise

        known: list[Rect] = []  # where hidden windows were last seen, and since when
        since = float("-inf")

        def private() -> Image.Image:
            nonlocal known, since
            give_up = time.monotonic() + PATIENCE
            while True:
                try:
                    before = privacy.rects(d)
                    began = time.monotonic()
                    image = grab()
                    after = privacy.rects(d)
                except Exception:
                    return Image.new("RGB", grab().size)
                if before == after == known and began - since >= STILL:
                    blackout(image, (left, top), known)
                    return image
                if before != after or after != known:
                    known, since = after, time.monotonic()
                if time.monotonic() > give_up:
                    return Image.new("RGB", image.size)
                time.sleep(0.02)

        private.close = close
        return private

    return build
