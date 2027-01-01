"""Continuous screen capture that keeps only the newest frame."""

import contextlib
import io
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import mss
from PIL import Image, ImageChops

THUMB = (320, 180)
PIXEL_DELTA = 12  # brightness change that makes a thumbnail cell "changed"
MIN_CELLS = 8  # fewer changed cells than this is noise, e.g. a blinking caret

def thumbnail(image: Image.Image, ignore: tuple[int, int, int, int] | None = None) -> Image.Image:
    """A small grey copy for spotting changes. `ignore` (left, top, width, height in
    image pixels) is blanked, so our own badge appearing doesn't count as a change."""
    small = image.convert("L").resize(THUMB)
    if ignore:
        small.paste(0, _cells(ignore, image.size))
    return small


def _cells(area: tuple[int, int, int, int], size: tuple[int, int]) -> tuple[int, int, int, int]:
    """The thumbnail cells that an area of the picture touches."""
    sx, sy = THUMB[0] / size[0], THUMB[1] / size[1]
    left, top, width, height = area
    return (
        int(left * sx) - 1, int(top * sy) - 1,
        int((left + width) * sx) + 2, int((top + height) * sy) + 2,
    )  # fmt: skip


def changed(before: Image.Image, after: Image.Image) -> bool:
    histogram = ImageChops.difference(before, after).histogram()
    return sum(histogram[PIXEL_DELTA + 1 :]) >= MIN_CELLS


def _blank(small: Image.Image, cells: set) -> Image.Image:
    small = small.copy()
    for box in cells:
        small.paste(0, box)
    return small


def jpeg(image: Image.Image, max_side: int, quality: int = 80) -> bytes:
    image = image.copy()
    image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality)
    return out.getvalue()


def crop(image: Image.Image, x: int, y: int, width: int, height: int) -> Image.Image:
    """Crop using 0-1000 coordinates, so callers need not know the resolution."""
    if not (0 <= x < 1000 and 0 <= y < 1000 and width > 0 and height > 0):
        raise ValueError("x and y must be 0-999; width and height must be positive")
    w, h = image.size
    left, top = x * w // 1000, y * h // 1000
    right = max(left + 1, min(1000, x + width) * w // 1000)
    bottom = max(top + 1, min(1000, y + height) * h // 1000)
    return image.crop((left, top, right, bottom))


# Every new X connection asks libXau for the authority file name. When XAUTHORITY
# is unset (MCP clients strip it) libXau builds that name in one shared buffer with
# no lock, so two threads connecting at once corrupt memory and abort the process.
_CONNECT = threading.Lock()


def connect() -> mss.MSS:
    """Open a capture session. Always use this rather than mss.MSS()."""
    with _CONNECT:
        return mss.MSS()


def mss_grabber(monitor: int = 1) -> Callable[[], Image.Image]:
    """Build a grabber. Call this on the thread that will use it.

    The result has a `close()` that releases its X connection.
    """
    session = connect()
    try:
        if not 1 <= monitor < len(session.monitors):
            raise ValueError(f"Monitor {monitor} not found")
        area = session.monitors[monitor]
    except Exception:
        session.close()
        raise

    def grab() -> Image.Image:
        raw = session.grab(area)
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    grab.close = session.close
    return grab


def monitor_bounds(monitor: int = 1) -> tuple[int, int, int, int]:
    with connect() as session:
        if not 1 <= monitor < len(session.monitors):
            raise ValueError(f"Monitor {monitor} not found")
        area = session.monitors[monitor]
        return area["left"], area["top"], area["width"], area["height"]


def monitor_list() -> list[tuple[int, int, int, int]]:
    """Every monitor as left, top, width, height. Number 1 is the first."""
    with connect() as session:
        return [(m["left"], m["top"], m["width"], m["height"]) for m in session.monitors[1:]]


SLOW = 5  # extra seconds a capture may take before it counts as broken


@dataclass(frozen=True)
class Frame:
    image: Image.Image
    version: int  # increases only when the screen changes meaningfully


class LiveScreen:
    """Captures while in use and stops after `idle` seconds without a request."""

    def __init__(
        self,
        make_grabber: Callable[[], Callable[[], Image.Image]] = mss_grabber,
        fps: float = 10,
        idle: float = 30,
        ignore: Callable[[], tuple[int, int, int, int] | None] | None = None,
    ):
        self._make_grabber = make_grabber
        self._ignore = ignore
        self._interval = 1 / fps
        self._idle = idle
        self._cond = threading.Condition()
        self._running = False
        self._waiting = 0
        self._last_used = 0.0
        self._image: Image.Image | None = None
        self._grabbed_at = 0.0
        self._baseline: Image.Image | None = None
        self._covered: set = set()  # thumbnail cells blacked out in the baseline
        self._version = 0
        self._error: Exception | None = None
        self._source = 0  # increases when capture moves to another monitor

    def switch(self) -> None:
        """Capture something else: drop the current grabber and build a new one.

        The first frame from the new one always counts as a new version.
        """
        with self._cond:
            self._source += 1
            was_running, self._running = self._running, False
            self._image = self._baseline = self._error = None
            self._grabbed_at = 0.0
            if was_running:
                self._start()  # anyone waiting for a change sees the new monitor

    @property
    def running(self) -> bool:
        with self._cond:
            return self._running

    def start(self) -> None:
        with self._cond:
            self._start()

    def _start(self) -> None:
        self._last_used = time.monotonic()
        if not self._running:
            self._running = True
            self._error = None
            threading.Thread(
                target=self._capture, args=(self._source,), daemon=True
            ).start()

    def read(self, since: int = 0, timeout: float = 5) -> Frame | None:
        """Return a frame grabbed after this call began.

        With `since`, wait for a version newer than it, or return None on timeout.
        The timeout is for the change: a capture that is merely slow gets longer.
        """
        with self._cond:
            called = time.monotonic()
            self._start()
            self._waiting += 1
            try:
                ready = self._cond.wait_for(
                    lambda: self._error
                    or (self._grabbed_at >= called and self._version > since),
                    timeout,
                )
                if not ready and self._grabbed_at < called:
                    self._cond.wait_for(
                        lambda: self._error or self._grabbed_at >= called, SLOW
                    )
                    ready = self._version > since
            finally:
                self._waiting -= 1
                self._last_used = time.monotonic()
            if self._error:
                raise RuntimeError(f"Screen capture failed: {self._error}")
            if self._grabbed_at < called:
                raise RuntimeError("Screen capture timed out")
            if not ready:
                return None
            return Frame(self._image, self._version)

    def _capture(self, source: int) -> None:
        grab = None
        try:
            grab = self._make_grabber()
            while True:
                started = time.monotonic()
                image = grab()
                small = thumbnail(image, self._ignore() if self._ignore else None)
                covered = {_cells(area, image.size) for area in image.info.get("covered", ())}
                with self._cond:
                    if source != self._source:
                        return  # switched away while grabbing
                    # Compare with the last *version*, so slow changes add up.
                    # What we blacked out, now or then, says nothing about the screen.
                    hidden = self._covered | covered
                    if self._baseline is None or changed(
                        _blank(self._baseline, hidden), _blank(small, hidden)
                    ):
                        self._baseline, self._covered = small, covered
                        self._version += 1
                    elif covered != self._covered:  # take what is there now, or newly isn't
                        for box in hidden:
                            self._baseline.paste(small.crop(box), box)
                        self._covered = covered
                    self._image, self._grabbed_at = image, started
                    self._cond.notify_all()
                    if (
                        not self._waiting
                        and time.monotonic() - self._last_used > self._idle
                    ):
                        self._running = False
                        self._image = None
                        return
                time.sleep(max(0, self._interval - (time.monotonic() - started)))
        except Exception as error:
            with self._cond:
                if source == self._source:
                    self._error = error
                    self._running = False
                    self._cond.notify_all()
        finally:
            close = getattr(grab, "close", None)  # only real capture has one
            if close:
                with contextlib.suppress(Exception):  # the display may be gone
                    close()
