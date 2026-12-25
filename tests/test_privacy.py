import itertools
import time

import pytest
from PIL import Image
from Xlib import X, Xatom

from live_screen.control import Control, Keyboard
from live_screen.guard import Paused
from live_screen.privacy import Privacy, Private, private_grabber
from test_windows import allow, make_window


@pytest.fixture
def desktop(x11):
    """A bank window and a notes window, both mapped, with a fake window manager's list."""
    root = x11.screen().root
    bank = make_window(x11, "Online Banking - Brave", "Brave-browser")
    notes = make_window(x11, "notes.txt - gedit", "Gedit")
    bank.configure(x=100, y=100, width=300, height=200)
    notes.configure(x=500, y=300, width=200, height=100)
    for w in (bank, notes):
        w.map()
    root.change_property(
        x11.intern_atom("_NET_CLIENT_LIST"), Xatom.WINDOW, 32, [bank.id, notes.id]
    )
    root.change_property(x11.intern_atom("_NET_CURRENT_DESKTOP"), Xatom.CARDINAL, 32, [0])
    x11.sync()
    yield bank, notes
    root.delete_property(x11.intern_atom("_NET_CLIENT_LIST"))
    for w in (bank, notes):
        w.destroy()
    x11.sync()


def white_screen():
    return Image.new("RGB", (1280, 800), "white")


def test_hidden_window_is_black_in_every_frame_and_others_are_not(x11, desktop):
    grab = private_grabber(lambda: white_screen, Privacy(["banking"]), lambda: (0, 0))()
    image = grab()
    assert image.getpixel((200, 150)) == (0, 0, 0)
    assert image.getpixel((399, 299)) == (0, 0, 0)
    assert image.getpixel((600, 350)) == (255, 255, 255)  # gedit stays visible
    assert image.getpixel((50, 50)) == (255, 255, 255)


def test_matches_app_name_too(x11, desktop):
    image = private_grabber(lambda: white_screen, Privacy(["brave"]), lambda: (0, 0))()()
    assert image.getpixel((200, 150)) == (0, 0, 0)


def test_a_moving_window_is_never_shown(x11, desktop):
    """It could be anywhere between where it was before and after the picture."""
    bank, _ = desktop
    moves = iter(range(110, 150, 10))

    def grab():
        position = next(moves, None)
        if position:  # dragged diagonally while the first four pictures are taken
            bank.configure(x=position, y=position)
            x11.sync()
        image = white_screen()
        image.putpixel((0, 0), (0, 0, 1) if position else (255, 255, 255))
        return image

    image = private_grabber(lambda: grab, Privacy(["banking"]), lambda: (0, 0))()()
    assert image.getpixel((0, 0)) == (255, 255, 255)  # taken after it came to rest
    assert image.getpixel((150, 150)) == (0, 0, 0)
    assert image.getpixel((600, 350)) == (255, 255, 255)


def test_a_window_that_will_not_stay_still_blanks_the_picture(x11, desktop):
    bank, _ = desktop
    positions = itertools.cycle((100, 110))

    def grab():
        bank.configure(x=next(positions))
        x11.sync()
        return white_screen()

    began = time.monotonic()
    image = private_grabber(lambda: grab, Privacy(["banking"]), lambda: (0, 0))()()
    assert image.getcolors() == [(1280 * 800, (0, 0, 0))]
    assert time.monotonic() - began < 2


def test_frame_is_blanked_if_windows_cannot_be_read(x11, desktop, monkeypatch):
    privacy = Privacy(["banking"])
    build = private_grabber(lambda: white_screen, privacy, lambda: (0, 0))
    grab = build()
    monkeypatch.setattr(privacy, "rects", lambda d: 1 / 0)
    assert grab().getpixel((600, 350)) == (0, 0, 0)


def test_nothing_changes_without_patterns(x11):
    build = lambda: white_screen  # noqa: E731
    assert private_grabber(build, Privacy([]), lambda: (0, 0)) is build


def test_cannot_click_or_scroll_a_hidden_window(x11, desktop):
    control = Control((0, 0, 1280, 800), Privacy(["banking"]))
    try:
        with pytest.raises(Private, match="private"):
            control.click(200, 250, allow)  # (256, 200) is inside the bank window
        with pytest.raises(Private):
            control.scroll(200, 250, 3, allow)
        control.click(500, 400, allow)  # (640, 320) is the notes window
    finally:
        control.close()


def test_cannot_type_while_a_hidden_window_has_focus(x11, desktop):
    bank, notes = desktop
    root = x11.screen().root
    control = Control((0, 0, 1280, 800), Privacy(["banking"]))
    try:
        root.change_property(x11.intern_atom("_NET_ACTIVE_WINDOW"), Xatom.WINDOW, 32, [bank.id])
        x11.sync()
        with pytest.raises(Private):
            control.type("hunter2", allow)
        with pytest.raises(Private):
            control.press("enter", allow)
        root.change_property(x11.intern_atom("_NET_ACTIVE_WINDOW"), Xatom.WINDOW, 32, [notes.id])
        x11.sync()
        control.press("enter", allow)
    finally:
        root.delete_property(x11.intern_atom("_NET_ACTIVE_WINDOW"))
        control.close()


def test_cannot_focus_a_hidden_window_and_errors_do_not_leak_names(x11, desktop):
    control = Control((0, 0, 1280, 800), Privacy(["banking"]))
    try:
        with pytest.raises(Private):
            control.focus("banking", allow)
        with pytest.raises(ValueError) as error:
            control.focus("chrome", allow)
        assert "Banking" not in str(error.value)
    finally:
        control.close()


def test_cannot_open_a_hidden_app(x11, tmp_path, monkeypatch):
    mark = tmp_path / "started"
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "none"))
    folder = tmp_path / "home" / "applications"
    folder.mkdir(parents=True)
    (folder / "vault.desktop").write_text(
        f"[Desktop Entry]\nType=Application\nName=Password Vault\nExec=touch {mark}\n"
    )
    control = Control((0, 0, 1280, 800), Privacy(["vault"]))
    try:
        with pytest.raises(Private):
            control.open_app("password vault", allow, wait=0.1)
    finally:
        control.close()
    time.sleep(0.2)
    assert not mark.exists()


def test_patterns_from_environment(monkeypatch):
    monkeypatch.setenv("LIVE_SCREEN_HIDE", " Bank , 1Password,,")
    assert Privacy.from_env().patterns == ["bank", "1password"]
    monkeypatch.delenv("LIVE_SCREEN_HIDE")
    assert not Privacy.from_env()


def test_no_window_list_is_an_error_not_an_empty_desktop(x11):
    from live_screen import windows

    with pytest.raises(RuntimeError, match="window manager"):
        windows.list_windows(x11)


def test_frame_goes_black_and_input_is_refused_when_no_window_list(x11):
    privacy = Privacy(["banking"])
    image = private_grabber(lambda: white_screen, privacy, lambda: (0, 0))()()
    assert image.getpixel((600, 350)) == (0, 0, 0)
    control = Control((0, 0, 1280, 800), privacy)
    try:
        with pytest.raises(RuntimeError):
            control.click(500, 400, allow)
        with pytest.raises(RuntimeError):
            control.type("x", allow)
    finally:
        control.close()


def test_typing_stops_when_a_hidden_app_takes_focus_mid_text(x11, desktop):
    bank, notes = desktop
    root = x11.screen().root
    control = Control((0, 0, 1280, 800), Privacy(["banking"]))
    typed = []
    control._tap = lambda code, held: typed.append(code)
    calls = 0

    def check():
        nonlocal calls
        calls += 1
        if calls == 4:  # something steals focus while we type
            root.change_property(
                x11.intern_atom("_NET_ACTIVE_WINDOW"), Xatom.WINDOW, 32, [bank.id]
            )
            x11.sync()

    try:
        root.change_property(x11.intern_atom("_NET_ACTIVE_WINDOW"), Xatom.WINDOW, 32, [notes.id])
        x11.sync()
        with pytest.raises(Private):
            control.type("abcdefgh", check)
    finally:
        root.delete_property(x11.intern_atom("_NET_ACTIVE_WINDOW"))
        control.close()
    assert 0 < len(typed) < 8


def test_pointer_cannot_glide_across_a_hidden_window(x11, desktop):
    control = Control((0, 0, 1280, 800), Privacy(["banking"]))
    try:
        control._input(X.MotionNotify, x=50, y=200)  # left of the bank window
        with pytest.raises(Private):
            control.move(900, 250, allow)  # ends right of it, path crosses it
        control._input(X.MotionNotify, x=50, y=40)
        control.move(900, 50, allow)  # along the top, above it: fine
        control._input(X.MotionNotify, x=200, y=150)  # already inside it
        control.move(900, 250, allow)  # leaving it is allowed
        control._input(X.MotionNotify, x=200, y=150)
        with pytest.raises(Private):
            control.move(250, 300, allow)  # staying inside it is not
    finally:
        control.close()


def test_button_events_recheck_the_pointer_after_the_move(x11, desktop, monkeypatch):
    control = Control((0, 0, 1280, 800), Privacy(["banking"]))
    try:
        # A hidden window appeared under the pointer after the move was approved.
        monkeypatch.setattr(
            control, "move", lambda x, y, check: control._input(X.MotionNotify, x=256, y=200)
        )
        with pytest.raises(Private):
            control.click(500, 400, allow)
        with pytest.raises(Private):
            control.scroll(500, 400, 3, allow)
    finally:
        control.close()


@pytest.mark.parametrize("act", [lambda c, ok: c.click(500, 400, ok), lambda c, ok: c.scroll(500, 400, 3, ok)])
def test_nothing_is_pressed_if_stopped_during_the_privacy_check(x11, desktop, act):
    control = Control((0, 0, 1280, 800), Privacy(["banking"]))
    pressed, stopped = [], False
    control._press = pressed.append
    look = control._pointer_not_private

    def slow_look():
        nonlocal stopped
        look()
        stopped = True  # the user grabs the mouse while windows are being read

    def check():
        if stopped:
            raise Paused("stopped")

    control._pointer_not_private = slow_look
    try:
        with pytest.raises(Paused):
            act(control, check)
        assert pressed == []
    finally:
        control.close()


def test_borrowed_key_is_not_typed_into_an_app_that_took_focus_meanwhile(
    x11, desktop, monkeypatch
):
    bank, notes = desktop
    root, active = x11.screen().root, x11.intern_atom("_NET_ACTIVE_WINDOW")
    root.change_property(active, Xatom.WINDOW, 32, [notes.id])
    x11.sync()
    control = Control((0, 0, 1280, 800), Privacy(["banking"]))
    typed = []
    control._tap = lambda code, held: typed.append(code)
    borrow = Keyboard._borrow

    def slow_borrow(self, symbol):
        borrow(self, symbol)
        root.change_property(active, Xatom.WINDOW, 32, [bank.id])
        x11.sync()

    monkeypatch.setattr(Keyboard, "_borrow", slow_borrow)
    try:
        with pytest.raises(Private):
            control.type("中", allow)  # on no keyboard layout here
        assert typed == []
    finally:
        control.close()
        root.delete_property(active)
        x11.sync()
