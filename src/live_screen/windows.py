"""List and raise windows through the window manager (EWMH), including minimized ones."""

from dataclasses import dataclass

from Xlib import X, display, protocol


@dataclass(frozen=True)
class Window:
    id: int
    title: str
    app: str
    minimized: bool


def _text(value) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


def describe_window(d: display.Display, window_id: int) -> Window | None:
    """Read one window, or None if it has closed."""
    atom = d.intern_atom
    window = d.create_resource_object("window", window_id)
    try:
        name = window.get_full_property(atom("_NET_WM_NAME"), X.AnyPropertyType)
        title = _text(name.value) if name else (window.get_wm_name() or "")
        app = (window.get_wm_class() or ("", ""))[1]
        state = window.get_full_property(atom("_NET_WM_STATE"), X.AnyPropertyType)
    except Exception:
        return None
    hidden = bool(state) and atom("_NET_WM_STATE_HIDDEN") in state.value
    return Window(window_id, _text(title), _text(app), hidden)


def list_windows(d: display.Display) -> list[Window]:
    """Open windows. Raises if the window manager gives no list, which is not the same
    as an empty desktop: callers that protect privacy must not treat it as one."""
    listed = d.screen().root.get_full_property(
        d.intern_atom("_NET_CLIENT_LIST"), X.AnyPropertyType
    )
    if listed is None:
        raise RuntimeError("The window manager does not provide a list of windows.")
    found = (describe_window(d, window_id) for window_id in listed.value)
    return [w for w in found if w]


def find(windows: list[Window], query: str) -> Window:
    query = query.strip().lower()
    if not query:
        raise ValueError("Say which window, for example a name like Brave.")
    matches = [w for w in windows if query in w.app.lower() or query in w.title.lower()]
    exact = [w for w in matches if w.app.lower() == query]
    matches = exact or matches
    if not matches:
        raise ValueError(f"No window matches {query!r}. Open: {describe(windows)}")
    if len(matches) > 1:
        raise ValueError(f"More than one window matches {query!r}: {describe(matches)}")
    return matches[0]


def describe(windows: list[Window]) -> str:
    return "; ".join(
        f"{w.app}: {w.title}" + (" (minimized)" if w.minimized else "") for w in windows
    ) or "none"


def raise_window(d: display.Display, window: Window) -> None:
    """Ask the window manager to show, un-minimize and focus a window."""
    root = d.screen().root
    event = protocol.event.ClientMessage(
        window=d.create_resource_object("window", window.id),
        client_type=d.intern_atom("_NET_ACTIVE_WINDOW"),
        data=(32, [2, X.CurrentTime, 0, 0, 0]),  # 2: a request from a pager or tool
    )
    root.send_event(
        event, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask
    )
    d.sync()
