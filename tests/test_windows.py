import time

import pytest
from Xlib import X, Xatom

from live_screen import windows
from live_screen.control import Control
from live_screen.windows import Window


def allow():
    pass


def make_window(x11, title, app, hidden=False):
    root = x11.screen().root
    window = root.create_window(0, 0, 100, 100, 0, x11.screen().root_depth)
    window.change_property(x11.intern_atom("_NET_WM_NAME"), x11.intern_atom("UTF8_STRING"), 8, title.encode())
    window.set_wm_class(app.lower(), app)
    if hidden:
        window.change_property(
            x11.intern_atom("_NET_WM_STATE"), Xatom.ATOM, 32, [x11.intern_atom("_NET_WM_STATE_HIDDEN")]
        )
    return window


@pytest.fixture
def desktop(x11):
    """Pretend to be a window manager: publish a window list and watch for requests."""
    root = x11.screen().root
    made = [
        make_window(x11, "Docs - Brave", "Brave-browser", hidden=True),
        make_window(x11, "notes.txt - gedit", "Gedit"),
        make_window(x11, "Terminal", "Xfce4-terminal"),
    ]
    root.change_property(
        x11.intern_atom("_NET_CLIENT_LIST"), Xatom.WINDOW, 32, [w.id for w in made]
    )
    root.change_attributes(event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
    x11.sync()
    yield made
    root.delete_property(x11.intern_atom("_NET_CLIENT_LIST"))
    root.change_attributes(event_mask=0)
    for w in made:
        w.destroy()
    x11.sync()


def test_lists_windows_including_minimized(x11, desktop):
    found = windows.list_windows(x11)
    assert [(w.title, w.app, w.minimized) for w in found] == [
        ("Docs - Brave", "Brave-browser", True),
        ("notes.txt - gedit", "Gedit", False),
        ("Terminal", "Xfce4-terminal", False),
    ]


def test_find_by_app_or_title_and_explains_misses():
    found = [Window(1, "Docs - Brave", "Brave-browser", True), Window(2, "Notes", "Gedit", False)]
    assert windows.find(found, "brave").id == 1
    assert windows.find(found, "notes").id == 2
    with pytest.raises(ValueError, match="Brave-browser: Docs - Brave \\(minimized\\)"):
        windows.find(found, "chrome")
    with pytest.raises(ValueError, match="More than one"):
        windows.find(found + [Window(3, "Other", "Gedit", False)], "gedit")
    with pytest.raises(ValueError):
        windows.find(found, " ")


def test_focus_asks_the_window_manager_to_activate(x11, desktop):
    control = Control((0, 0, 1280, 800))
    try:
        control.focus("brave", allow)
    finally:
        control.close()
    time.sleep(0.05)
    x11.sync()
    messages = [e for e in (x11.next_event() for _ in range(x11.pending_events())) if e.type == X.ClientMessage]
    (message,) = messages
    assert message.window.id == desktop[0].id
    assert message.client_type == x11.intern_atom("_NET_ACTIVE_WINDOW")


def test_focus_does_nothing_when_paused(x11, desktop):
    from live_screen.guard import Paused

    def paused():
        raise Paused

    control = Control((0, 0, 1280, 800))
    try:
        with pytest.raises(Paused):
            control.focus("brave", paused)
    finally:
        control.close()
    x11.sync()
    assert not [e for e in (x11.next_event() for _ in range(x11.pending_events())) if e.type == X.ClientMessage]
