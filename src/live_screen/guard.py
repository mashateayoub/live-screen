"""Shows what the agent is doing and lets the user stop it.

X11 reports which device each event came from. Simulated input arrives from the
XTEST devices, so anything else is a person touching a mouse or keyboard.
"""

import select
import struct
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from PIL import Image, ImageDraw, ImageFont
from Xlib import X, Xatom, display, error
from Xlib.ext import ge, shape, xinput

from .privacy import Rect, blackout
from .screen import connect

IDLE, WATCHING, CONTROL, PAUSED, LISTENING = "idle", "watching", "control", "paused", "listening"
PAUSED_LISTENING = "paused, listening"
BADGES = {
    WATCHING: ("Agent can see your screen", "#1f5fbf"),
    CONTROL: ("Agent in control. Move the mouse to stop", "#b3261e"),
    PAUSED: ("Agent paused. Click here to resume", "#4a4a4a"),
    LISTENING: ("Agent is listening to you", "#1e7a46"),
    PAUSED_LISTENING: ("Paused, but listening. Click to resume", "#1e7a46"),
}
SIZE = (300, 28)
CAPTION = (460, 48)  # your words while you speak, above the badge
CAPTIONS = "_LIVE_SCREEN_CAPTIONS"  # lists the windows with those, of every live-screen that runs
FADE = 0.5  # seconds a desktop may go on drawing a window that is gone
MARGIN = 48
TICK = 0.02
SETTLE = 0.3  # quiet time needed before an action starts
MOTION_EVENTS = 3  # ignore a single jitter from a sensitive mouse
MOTION_WINDOW = 0.3
RAW_EVENTS = (
    xinput.RawKeyPressMask | xinput.RawButtonPressMask | xinput.RawMotionMask
)

Area = tuple[int, int, int, int]  # left, top, width, height


class Paused(Exception):
    """The user has control."""


def is_xtest(name: str) -> bool:
    return "XTEST" in name


class Guard:
    def __init__(
        self,
        watching: Callable[[], bool] = lambda: False,
        simulated: Callable[[str], bool] = is_xtest,
        area: Callable[[], Area] | None = None,
    ):
        self._watching = watching
        self._simulated = simulated
        self._area = area
        self._cond = threading.Condition()
        self._started = False
        self._closed = False
        self._thread: threading.Thread | None = None
        self._error: Exception | None = None
        self._acting = False
        self._controlled = False
        self._paused = False
        self._listening = 0  # calls that have the microphone open
        self._shown = IDLE
        self._last_human = 0.0
        self._motions: list[float] = []
        self.badge_position = (0, 0)
        self._moved = False
        self._words = ("", "")  # what the user is saying: the final part, and the rest

    def caption(self, sure: str, rest: str) -> None:
        """Show the user what is understood of what they are saying."""
        with self._cond:
            self._words = (sure, rest)

    def relocate(self) -> None:
        """The watched monitor changed: move the badge there."""
        with self._cond:
            self._moved = True
            self._shown = ""  # so show() waits until it has moved

    @property
    def state(self) -> str:
        with self._cond:
            return self._state()

    def _state(self) -> str:
        if self._paused:
            return PAUSED_LISTENING if self._listening else PAUSED
        if self._acting:
            return CONTROL
        if self._listening:  # an open microphone matters more than what was done before
            return LISTENING
        if self._controlled:
            return CONTROL
        return WATCHING if self._watching() else IDLE

    def show(self) -> None:
        """Start if needed, and wait until the badge matches the current state."""
        with self._cond:
            if not self._started:
                self._started = True
                self._error = None
                self._shown = ""
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
            self._cond.wait_for(
                lambda: self._error or self._shown == self._state(), timeout=3
            )
            if self._error:
                raise RuntimeError(f"Stop control unavailable: {self._error}")
            if self._shown != self._state():
                raise RuntimeError("Stop control did not respond")

    def close(self) -> None:
        self._closed = True
        if self._thread:
            self._thread.join()

    def check(self) -> None:
        """Raise if the user has taken over, or if we could no longer tell."""
        with self._cond:
            if self._error:
                raise RuntimeError(f"Stop control unavailable: {self._error}")
            if self._paused:
                raise Paused(
                    "The user took control. Stop, and tell them to click the "
                    "badge on their screen when they want you to continue."
                )

    @contextmanager
    def listening(self) -> Iterator[None]:
        """Show on the badge that the microphone is open."""
        with self._cond:
            self._listening += 1
        try:
            self.show()
            yield
        finally:
            with self._cond:
                self._listening -= 1
                if not self._listening:
                    self._words = ("", "")

    @contextmanager
    def action(self) -> Iterator[Callable[[], None]]:
        """Hold control for one action. Call the yielded check before each input."""
        self.show()
        self.check()
        deadline = time.monotonic() + 3
        while time.monotonic() - self._last_human < SETTLE:
            if time.monotonic() > deadline:
                raise Paused("The user is busy with the mouse or keyboard. Try later.")
            time.sleep(TICK)
        with self._cond:
            if self._acting:
                raise RuntimeError("Another action is still running")
            self._acting = self._controlled = True
            self._motions.clear()
        try:
            self.show()
            self.check()
            yield self.check
        finally:
            with self._cond:
                self._acting = False

    def _run(self) -> None:
        try:
            self._loop()
        except Exception as error:
            with self._cond:
                self._error = error
                self._started = False
                self._cond.notify_all()

    def _loop(self) -> None:
        d = display.Display()
        try:
            self._watch(d)
        finally:
            d.close()

    def _watch(self, d) -> None:
        root = d.screen().root
        # Before 2.2, raw events go missing while another app has a menu open.
        xinput.XIQueryVersion(
            display=d.display,
            opcode=d.display.get_extension_major(xinput.extname),
            major_version=2,
            minor_version=2,
        )
        root.xinput_select_events([(xinput.AllDevices, RAW_EVENTS)])
        escape = d.keysym_to_keycode(0xFF1B)
        badge = Badge(d, self._area() if self._area else None)
        self.badge_position = badge.position
        caption = Caption(d)
        ignored = self._ignored_devices(d)
        while not self._closed:
            with self._cond:
                if not self._acting and not self._watching():
                    self._controlled = False
                state = self._state()
                moved, self._moved = self._moved, False
                words = self._words
            if moved and self._area:
                badge.place(self._area())
                self.badge_position = badge.position
            if words != caption.words or moved and any(words):
                caption.show(words, caption_area(badge.position))
            if state != self._shown:
                badge.show(state)
                with self._cond:
                    if not self._moved:
                        self._shown = state
                        self._cond.notify_all()
            if not d.pending_events():
                select.select([d.fileno()], [], [], TICK)
            while d.pending_events():
                event = d.next_event()
                if event.type == X.Expose:
                    badge.draw()
                    caption.draw()
                elif event.type == ge.GenericEventCode and isinstance(
                    event.data, bytes
                ):
                    device, _, detail = struct.unpack_from("=HII", event.data)
                    if device not in ignored:
                        self._human(event.evtype, detail, escape, badge, root)
                elif event.type == X.MappingNotify:
                    d.refresh_keyboard_mapping(event)

    def _ignored_devices(self, d) -> set[int]:
        # Master devices repeat what their slaves report, so skip them too.
        masters = (xinput.MasterPointer, xinput.MasterKeyboard)
        return {
            device.deviceid
            for device in d.xinput_query_device(xinput.AllDevices).devices
            if device.use in masters or self._simulated(device.name)
        }

    def _human(self, kind: int, detail: int, escape: int, badge, root) -> None:
        now = time.monotonic()
        on_badge = False
        if kind == xinput.RawButtonPress and detail == 1:
            pointer = root.query_pointer()
            on_badge = badge.contains(pointer.root_x, pointer.root_y)
        with self._cond:
            if kind == xinput.RawMotion:
                recent = [t for t in self._motions if now - t < MOTION_WINDOW]
                self._motions = [*recent, now]
                if len(self._motions) < MOTION_EVENTS:
                    return
            self._last_human = now
            if self._paused:
                if on_badge:
                    self._paused = self._controlled = False
            elif self._acting or (
                self._controlled and kind == xinput.RawKeyPress and detail == escape
            ):
                self._paused = True


def badge_position(area: Area) -> tuple[int, int]:
    left, top, width, height = area
    return left + width - SIZE[0] - 16, top + height - SIZE[1] - MARGIN


def caption_area(badge: tuple[int, int]) -> Area:
    """Above the badge, with the same right edge."""
    return badge[0] + SIZE[0] - CAPTION[0], badge[1] - CAPTION[1] - 6, *CAPTION


def captions(d) -> list[Rect]:
    """Where the user's words are on the screen now, whichever live-screen shows them."""
    found = []
    listed = d.screen().root.get_full_property(d.intern_atom(CAPTIONS), Xatom.WINDOW)
    for number in listed.value if listed else []:
        window = d.create_resource_object("window", number)
        try:
            if window.get_wm_name() != Caption.NAME:
                continue  # the number went to another program's window
            if window.get_attributes().map_state == X.IsViewable:
                g = window.get_geometry()
                found.append((g.x, g.y, g.x + g.width, g.y + g.height))
        except error.XError:
            continue  # that live-screen has ended
    return found


def without_captions(
    make_grabber: Callable[[], Callable[[], Image.Image]], origin: tuple[int, int]
) -> Callable[[], Image.Image]:
    """Black out the user's words in every picture: they are not for the agent."""
    grab = make_grabber()
    try:
        d = display.Display()  # used only on the capture thread
    except Exception:
        grab.close()
        raise
    seen: dict[Rect, float] = {}  # and until when it may still be on the screen

    def look() -> list[Rect]:
        now = time.monotonic()
        seen.update(dict.fromkeys(captions(d), now + FADE))
        return [area for area, until in seen.items() if until > now]

    def covered() -> Image.Image:
        before = look()
        image = grab()
        areas = {*before, *look()}
        blackout(image, origin, areas)
        # So that their coming and going doesn't count as a change of the screen.
        image.info["covered"] = [
            (left - origin[0], top - origin[1], right - left, bottom - top)
            for left, top, right, bottom in areas
        ]
        return image

    def close() -> None:
        try:
            grab.close()
        finally:
            d.close()

    covered.close = close
    return covered


def _corner_monitor() -> Area:
    """The real monitor nearest the bottom right. The desktop's own corner may be empty
    space when monitors differ in size."""
    with connect() as session:
        shown = [(m["left"], m["top"], m["width"], m["height"]) for m in session.monitors[1:]]
    return max(shown, key=lambda m: (m[0] + m[2], m[1] + m[3]))


class Caption:
    """What the user is saying, as two lines of text that clicks pass through."""

    NAME = "live-screen caption"

    def __init__(self, d):
        self._d = d
        self._listed = False
        self.words = ("", "")
        self._font = ImageFont.load_default(14)
        screen = d.screen()
        self._window = screen.root.create_window(
            0, 0, *CAPTION, 0, screen.root_depth, override_redirect=True, event_mask=X.ExposureMask
        )
        self._window.set_wm_name(self.NAME)
        self._window.shape_rectangles(shape.SO.Set, shape.SK.Input, X.Unsorted, 0, 0, [])
        self._gc = self._window.create_gc()

    def show(self, words: tuple[str, str], area: Area) -> None:
        self.words = words
        if any(words):
            if not self._listed:  # before it shows, so that no picture has it
                self._listed = True
                self._d.screen().root.change_property(
                    self._d.intern_atom(CAPTIONS), Xatom.WINDOW, 32, [self._window.id], X.PropModeAppend
                )
            self._window.configure(x=area[0], y=area[1], stack_mode=X.Above)
            self._window.map()
            self.draw()
        else:
            self._window.unmap()
        self._d.sync()

    def draw(self) -> None:
        if not any(self.words):
            return
        image = Image.new("RGB", CAPTION, "#202020")
        draw = ImageDraw.Draw(image)
        for row, line in enumerate(self._lines()):
            x = 10.0
            for word, sure in line:
                draw.text((x, 5 + row * 19), word, fill="white" if sure else "#a8a8a8", font=self._font)
                x += self._font.getlength(word + " ")
        self._window.put_pil_image(self._gc, 0, 0, image)

    def _lines(self) -> list[list[tuple[str, bool]]]:
        """The last two lines, each as words and whether they are final."""
        sure, rest = self.words
        lines: list[list[tuple[str, bool]]] = [[]]
        width = 0.0
        for word in [*((w, True) for w in sure.split()), *((w, False) for w in rest.split())]:
            length = self._font.getlength(word[0] + " ")
            if lines[-1] and width + length > CAPTION[0] - 20:
                lines.append([])
                width = 0.0
            lines[-1].append(word)
            width += length
        return lines[-2:]


class Badge:
    """A small always-on-top label. Clicks pass through unless it says paused."""

    def __init__(self, d, area: Area | None = None):
        self._d = d
        screen = d.screen()
        self.position = badge_position(area or _corner_monitor())
        self._state = IDLE
        self._window = screen.root.create_window(
            *self.position,
            *SIZE,
            0,
            screen.root_depth,
            override_redirect=True,
            event_mask=X.ExposureMask,
        )
        self._window.set_wm_name("live-screen")
        self._gc = self._window.create_gc()

    def place(self, area: Area) -> None:
        self.position = badge_position(area)
        self._window.configure(x=self.position[0], y=self.position[1])

    def contains(self, x: int, y: int) -> bool:
        left, top = self.position
        return left <= x < left + SIZE[0] and top <= y < top + SIZE[1]

    def show(self, state: str) -> None:
        self._state = state
        if state == IDLE:
            self._window.unmap()
        else:
            solid = [(0, 0, *SIZE)] if state in (PAUSED, PAUSED_LISTENING) else []
            self._window.shape_rectangles(
                shape.SO.Set, shape.SK.Input, X.Unsorted, 0, 0, solid
            )
            self._window.map()
            self._window.configure(stack_mode=X.Above)
            self.draw()
        self._d.sync()

    def draw(self) -> None:
        if self._state == IDLE:
            return
        text, color = BADGES[self._state]
        image = Image.new("RGB", SIZE, color)
        ImageDraw.Draw(image).text(
            (SIZE[0] / 2, SIZE[1] / 2),
            text,
            fill="white",
            anchor="mm",
            font=ImageFont.load_default(13),
        )
        self._window.put_pil_image(self._gc, 0, 0, image)
