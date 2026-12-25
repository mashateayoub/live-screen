import threading
import time

import pytest
from Xlib import XK, X, display
from Xlib.ext import xtest

from live_screen.control import Control
from live_screen.guard import Paused


def allow():
    pass


@pytest.fixture
def control(x11):
    control = Control((0, 0, 1280, 800))
    yield control
    control.close()


class Field(threading.Thread):
    """A focused window that decodes keys as an app does, reloading the layout."""

    def __init__(self, name):
        super().__init__(daemon=True)
        self.d = display.Display(name)
        self.window = self.d.screen().root.create_window(
            0, 0, 300, 200, 0, self.d.screen().root_depth,
            override_redirect=True, event_mask=X.KeyPressMask | X.KeyReleaseMask,
        )  # fmt: skip
        self.window.map()
        self.d.sync()
        self.window.set_input_focus(X.RevertToParent, X.CurrentTime)
        self.d.sync()
        self.text, self.states, self.down, self.open = "", [], set(), True
        self.start()

    def run(self):
        while self.open:
            while self.d.pending_events():
                self.handle(self.d.next_event())
            time.sleep(0.001)

    def handle(self, event):
        if event.type == X.MappingNotify:
            self.d.refresh_keyboard_mapping(event)
        elif event.type == X.KeyRelease:
            self.down.discard(event.detail)
        elif event.type == X.KeyPress:
            self.down.add(event.detail)
            shifted = bool(event.state & X.ShiftMask)
            symbol = self.d.keycode_to_keysym(event.detail, int(shifted))
            char = {XK.XK_Return: "\n", XK.XK_Tab: "\t"}.get(symbol)
            if not char and (symbol < 0x100 or symbol >= 0x1000000):
                char = chr(symbol & 0xFFFFFF)
                if event.state & X.LockMask and char.isalpha():
                    char = char.swapcase()
            self.text += char or ""
            self.states.append((symbol, event.state & 0xFF))

    def close(self):
        time.sleep(0.05)
        self.open = False
        self.join()
        self.d.close()


@pytest.fixture
def field(x11):
    field = Field(x11.display.get_display_name())
    yield field
    if field.open:
        field.close()


@pytest.mark.parametrize(
    "text",
    [
        "Hello, World! 123",
        "a+b=c; {x: [1, 2]} <tag> \"q\" 'p' ~/$HOME `ls` | \\ ^_^ @#%&*?",
        "line one\n\tline two",
        "Café déjà vu, naïve ñ Ü ß",
        "€5 → 日本語 مرحبا 🎉",
    ],
)
def test_types_exactly(control, field, text):
    control.type(text, allow)
    field.close()
    assert field.text == text
    assert not field.down


def test_caps_lock_does_not_change_the_text(x11, control, field):
    caps = x11.keysym_to_keycode(XK.XK_Caps_Lock)

    def toggle():
        xtest.fake_input(x11, X.KeyPress, caps)
        xtest.fake_input(x11, X.KeyRelease, caps)
        x11.sync()

    toggle()
    try:
        control.type("Hello World 1!", allow)
    finally:
        toggle()
    field.close()
    assert field.text == "Hello World 1!"


def test_layout_is_restored(x11, control, field):
    def layout():
        return [list(k) for k in x11.get_keyboard_mapping(8, 248)]

    before = [[s for s in row if s] for row in layout()]
    control.type("é→", allow)
    assert [[s for s in row if s] for row in layout()] == before


@pytest.mark.parametrize("text", ["Hello World", "日本語テキスト"])
def test_taking_over_stops_mid_text_and_releases_keys(control, field, text):
    calls = 0

    def take_over():
        nonlocal calls
        calls += 1
        if calls > 6:  # two checks per character
            raise Paused

    with pytest.raises(Paused):
        control.type(text, take_over)
    field.close()
    assert field.text == text[:3]
    assert not field.down


@pytest.mark.parametrize(
    "keys, symbol, state",
    [
        ("ctrl+l", XK.XK_l, X.ControlMask),
        ("Ctrl+Shift+T", XK.XK_T, X.ControlMask | X.ShiftMask),
        ("enter", XK.XK_Return, 0),
        ("alt+f4", XK.XK_F4, X.Mod1Mask),
        ("ctrl+plus", XK.XK_plus, X.ControlMask | X.ShiftMask),
        ("super", XK.XK_Super_L, 0),
        ("cmd+space", XK.XK_space, X.Mod4Mask),
    ],
)
def test_shortcuts(control, field, keys, symbol, state):
    control.press(keys, allow)
    field.close()
    assert field.states[-1] == (symbol, state)
    assert not field.down


@pytest.mark.parametrize("keys", ["", "ctrl+", "hyper+a", "ctrl+banana"])
def test_bad_shortcuts_send_nothing(control, field, keys):
    with pytest.raises(ValueError):
        control.press(keys, allow)
    field.close()
    assert field.states == []


def test_refuses_to_type_while_a_modifier_is_held(x11, control, field):
    ctrl = x11.keysym_to_keycode(XK.XK_Control_L)
    xtest.fake_input(x11, X.KeyPress, ctrl)
    x11.sync()
    try:
        with pytest.raises(RuntimeError, match="modifier"):
            control.type("w", allow)
    finally:
        xtest.fake_input(x11, X.KeyRelease, ctrl)
        x11.sync()
    field.close()
    assert field.text == ""


def test_altgr_counts_as_a_held_modifier_wherever_the_layout_puts_it():
    from live_screen.control import level_three

    class Fake:
        def get_modifier_mapping(self):
            rows = [[] for _ in range(8)]
            rows[7] = [108]  # Mod5 holds the AltGr key on this layout
            return rows

    table = [[0, 0]] * 6 + [[XK.string_to_keysym("ISO_Level3_Shift"), 0]]  # keycode 8 + 6 = 14
    assert level_three(Fake(), table, 8) == 0  # that key isn't on a modifier
    rows = Fake().get_modifier_mapping()
    rows[7] = [14]
    Fake.get_modifier_mapping = lambda self: rows
    assert level_three(Fake(), table, 8) == X.Mod5Mask
