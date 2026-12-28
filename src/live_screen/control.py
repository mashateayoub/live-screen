"""Simulated mouse and keyboard input through XTEST."""

import math
import time
from collections.abc import Callable

from Xlib import XK, X, display
from Xlib.ext import xtest

from live_screen import launcher, windows
from live_screen.privacy import Privacy, Private

XK.load_keysym_group("xkb")  # without this, python-xlib doesn't know ISO_Level3_Shift
STEP = 1 / 120
BUTTONS = {"left": 1, "middle": 2, "right": 3}
MODIFIERS = {
    "ctrl": "Control_L",
    "control": "Control_L",
    "shift": "Shift_L",
    "alt": "Alt_L",
    "super": "Super_L",
    "win": "Super_L",
    "cmd": "Super_L",
    "meta": "Super_L",
}
KEYS = {
    "enter": "Return",
    "return": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "tab": "Tab",
    "space": "space",
    "backspace": "BackSpace",
    "delete": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "pagedown": "Next",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "plus": "plus",
    **{f"f{n}": f"F{n}" for n in range(1, 13)},
}
HELD = X.ShiftMask | X.ControlMask | X.Mod1Mask | X.Mod4Mask
MAX_TEXT = 2000
Check = Callable[[], None]
HIDDEN = (
    "That app is private: the user chose to hide it. Do not open, read or use it, "
    "and do not try another way. Tell the user you were blocked."
)


def ease(t: float) -> float:
    """Start and finish gently."""
    return t * t * (3 - 2 * t)


def glide_time(distance: float) -> float:
    return min(0.45, 0.08 + distance / 4000)


class Control:
    """Use from one action at a time, with the check from Guard.action()."""

    def __init__(
        self, bounds: tuple[int, int, int, int], privacy: Privacy | None = None
    ):
        self._bounds = bounds  # left, top, width, height of the captured monitor
        self._privacy = privacy or Privacy([])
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
        if self._privacy.crosses(self._d, (start.root_x, start.root_y), (end_x, end_y)):
            raise Private(HIDDEN)  # the target, or anything on the way there
        dx, dy = end_x - start.root_x, end_y - start.root_y
        leaving = self._privacy.covers(self._d, start.root_x, start.root_y)
        duration = glide_time(math.hypot(dx, dy)) if dx or dy else 0
        began = time.monotonic()
        while (elapsed := time.monotonic() - began) < duration:
            part = ease(elapsed / duration)
            x, y = start.root_x + round(dx * part), start.root_y + round(dy * part)
            if not leaving and self._privacy.covers(self._d, x, y):
                raise Private(HIDDEN)  # a hidden window opened or moved onto the path
            check()  # last, because reading windows takes time and the user may stop us
            self._input(X.MotionNotify, x=x, y=y)
            time.sleep(STEP)
        if not leaving and self._privacy.covers(self._d, end_x, end_y):
            raise Private(HIDDEN)
        check()
        self._input(X.MotionNotify, x=end_x, y=end_y)

    def click(
        self,
        x: float,
        y: float,
        check: Check,
        button: str = "left",
        count: int = 1,
        verify: Check | None = None,
    ) -> None:
        """verify runs once the pointer has arrived, and may raise to call off the press."""
        if button not in BUTTONS:
            raise ValueError("button must be left, middle or right")
        if not 1 <= count <= 3:
            raise ValueError("count must be 1-3")
        self.move(x, y, check)
        time.sleep(0.03)  # let the target react to the pointer arriving
        if verify:
            verify()  # hovering can rename or move what is under the pointer
        for _ in range(count):
            self._pointer_not_private()
            check()
            self._press(BUTTONS[button])
            time.sleep(0.04)

    def scroll(self, x: float, y: float, amount: int, check: Check) -> None:
        if not 1 <= abs(amount) <= 30:
            raise ValueError("amount must be 1-30 down, or -1 to -30 up")
        self.move(x, y, check)
        for _ in range(abs(amount)):
            self._pointer_not_private()
            check()
            self._press(5 if amount > 0 else 4)
            time.sleep(0.015)

    def _pointer_not_private(self) -> None:
        """Windows can open or move after the move was approved; look again before each press."""
        at = self._d.screen().root.query_pointer()
        if self._privacy.covers(self._d, at.root_x, at.root_y):
            raise Private(HIDDEN)

    def _press(self, button: int) -> None:
        self._input(X.ButtonPress, button)
        self._input(X.ButtonRelease, button)

    def type(self, text: str, check: Check) -> None:
        if not 1 <= len(text) <= MAX_TEXT:
            raise ValueError(f"text must be 1-{MAX_TEXT} characters")
        text = text.replace("\r\n", "\n")
        if any(not c.isprintable() and c not in "\n\t" for c in text):
            raise ValueError("text contains control characters")
        self._not_private()
        keys = Keyboard(self._d)
        shift = keys.find(XK.string_to_keysym("Shift_L"))[0]
        try:
            for char in text:
                check()
                code, shifted = keys.for_char(char)
                # Borrowing a spare key takes time: focus may have changed, or the user
                # may have stopped us.
                self._not_private()
                check()
                self._tap(code, [shift] if shifted else [])
                time.sleep(0.008)
        finally:
            keys.restore()

    def press(self, shortcut: str, check: Check) -> None:
        *names, key = [part.strip() for part in shortcut.split("+")]
        if not names and key.lower() in MODIFIERS:
            names, key = [], MODIFIERS[key.lower()]  # a lone Super or Ctrl tap
        unknown = [n for n in names if n.lower() not in MODIFIERS]
        if unknown:
            raise ValueError(f"Unknown modifier: {unknown[0]}")
        if key in MODIFIERS.values():
            symbol = XK.string_to_keysym(key)
        elif key.lower() in KEYS:
            symbol = XK.string_to_keysym(KEYS[key.lower()])
        elif len(key) == 1:
            # Ctrl+L means the L key. Shift must be asked for by name.
            symbol = keysym(key.lower())
        else:
            raise ValueError(
                f"Unknown key: {key or shortcut}. Use names such as enter, esc, tab, "
                "up, f5, or a single character, with ctrl, shift, alt or super joined by +."
            )
        self._not_private()
        keys = Keyboard(self._d)
        found = keys.find(symbol)
        if not found:
            raise ValueError(f"{key} is not on this keyboard layout")
        code, shifted = found
        wanted = {MODIFIERS[n.lower()] for n in names}
        if shifted:
            wanted.add("Shift_L")
        held = [keys.find(XK.string_to_keysym(n))[0] for n in sorted(wanted)]
        self._not_private()  # reading the keyboard takes time
        check()
        self._tap(code, held)

    def focus(self, name: str, check: Check) -> None:
        everything = windows.list_windows(self._d)
        shown = [w for w in everything if not self._privacy.hides_window(w)]
        try:
            window = windows.find(shown, name)
        except ValueError:
            self._refuse_if_hidden(lambda: windows.find(everything, name))
            raise
        check()
        windows.raise_window(self._d, window)
        time.sleep(0.4)  # let the window manager animate it back

    def open_app(self, name: str, check: Check, wait: float = 8) -> None:
        """Start an installed app and wait for its window to appear."""
        everything = launcher.installed()
        shown = [
            a for a in everything if not self._privacy.hides(a.name, a.id, a.command[0])
        ]
        try:
            # Private words may match only a window's title, so we can't leave out the right app.
            app = launcher.find(shown, name, tell=not self._privacy)
        except ValueError:
            self._refuse_if_hidden(lambda: launcher.find(everything, name))
            raise
        before = self._window_ids()
        check()
        launcher.launch(app)
        end = time.monotonic() + wait
        while time.monotonic() < end:
            time.sleep(0.25)
            if self._window_ids() - before:
                time.sleep(0.5)  # let it finish drawing
                return

    def _window_ids(self) -> set[int]:
        try:
            return {w.id for w in windows.list_windows(self._d)}
        except RuntimeError:
            return set()  # no window list: we just can't tell when it appeared

    def _refuse_if_hidden(self, find: Callable[[], object]) -> None:
        """If the name the agent gave would have matched a hidden app, say it's private."""
        try:
            find()
        except ValueError:
            return  # it matches nothing either way, so the ordinary error is fine
        raise Private(HIDDEN)

    def _not_private(self) -> None:
        if self._privacy.active_hidden(self._d):
            raise Private(HIDDEN)

    def _tap(self, code: int, held: list[int]) -> None:
        pressed = []
        try:
            for key in [*held, code]:
                pressed.append(key)
                self._input(X.KeyPress, key)
        finally:
            for key in reversed(pressed):
                self._input(X.KeyRelease, key)


def keysym(char: str) -> int:
    if char == "\n":
        return XK.string_to_keysym("Return")
    if char == "\t":
        return XK.string_to_keysym("Tab")
    code = ord(char)
    return code if 0x20 <= code <= 0x7E or 0xA0 <= code <= 0xFF else 0x1000000 | code


def level_three(d, table: list[list[int]], first: int) -> int:
    """Modifier masks for AltGr-style keys, which sit on different modifiers by layout."""
    symbols = {XK.string_to_keysym("ISO_Level3_Shift"), XK.string_to_keysym("Mode_switch")}
    symbols.discard(0)  # 0 means "no such key", and unused slots are 0 too
    codes = {c for c, row in enumerate(table, first) if symbols & set(row)}
    mask = 0
    for index, keys in enumerate(d.get_modifier_mapping()):
        if codes & set(keys):
            mask |= 1 << index
    return mask


class Keyboard:
    """Finds keys on the current layout, and borrows a spare key for the rest."""

    def __init__(self, d):
        self._d = d
        state = d.screen().root.query_pointer().mask
        first = d.display.info.min_keycode
        count = d.display.info.max_keycode - first + 1
        table = [list(row) for row in d.get_keyboard_mapping(first, count)]
        if state & (HELD | level_three(d, table, first)):
            raise RuntimeError("A modifier key is held down. Nothing was typed.")
        self._caps = bool(state & X.LockMask)
        group = state >> 13 & 3
        self._keys: dict[int, tuple[int, bool]] = {}
        for base in {group * 2, 0}:
            for level in (0, 1):
                for code, row in enumerate(table, first):
                    if base + level < len(row) and row[base + level]:
                        place = (code, bool(level))
                        if base == group * 2:
                            self._keys.setdefault(row[base + level], place)
                        elif not any(row[group * 2 : group * 2 + 2]):
                            # Keys such as Enter exist only in the first group.
                            self._keys.setdefault(row[base + level], place)
        self._spare = next(
            (c for c, row in reversed([*enumerate(table, first)]) if not any(row)), None
        )
        self._borrowed: int | None = None

    def find(self, symbol: int) -> tuple[int, bool] | None:
        return self._keys.get(symbol)

    def for_char(self, char: str) -> tuple[int, bool]:
        if found := self.find(keysym(char)):
            code, shifted = found
            return code, shifted ^ (self._caps and char.isalpha())
        if self._spare is None:
            raise RuntimeError(f"Cannot type {char!r} on this keyboard layout")
        if self._borrowed != keysym(char):
            self._borrow(keysym(char))
        return self._spare, False

    def _borrow(self, symbol: int) -> None:
        # Apps reload the layout when it changes. Changing it again too soon
        # would make them read the next character for the previous key press.
        time.sleep(0.05)
        self._d.change_keyboard_mapping(self._spare, [[symbol, symbol]])
        self._d.sync()
        self._borrowed = symbol
        time.sleep(0.05)

    def restore(self) -> None:
        if self._borrowed is not None:
            self._borrow(0)
            self._borrowed = None
