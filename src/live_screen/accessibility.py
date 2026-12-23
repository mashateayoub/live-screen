"""Find the buttons, fields and menu items of the focused window through AT-SPI.

AT-SPI is the desktop's accessibility bus. Apps that support it say what each control
is called and where it sits, so an agent can ask for "Save" instead of guessing pixels.
Apps without support simply give nothing back, and the agent falls back to coordinates.
"""

import time
from dataclasses import dataclass

from jeepney import DBusAddress, new_method_call
from jeepney.io.blocking import DBusConnection, open_dbus_connection
from Xlib import X, Xatom, display

REGISTRY = "org.a11y.atspi.Registry"
ROOT = "/org/a11y/atspi/accessible/root"
ACCESSIBLE = "org.a11y.atspi.Accessible"
COMPONENT = "org.a11y.atspi.Component"
PROPERTIES = "org.freedesktop.DBus.Properties"

SHOWING, VISIBLE, ENABLED = 25, 30, 8  # AT-SPI state numbers

# What an agent might want to click or fill in, by AT-SPI role name.
CONTROLS = {
    "push button",
    "toggle button",
    "check box",
    "radio button",
    "menu item",
    "check menu item",
    "radio menu item",
    "menu",
    "entry",
    "text",  # GTK calls its text fields this
    "password text",
    "combo box",
    "link",
    "page tab",
    "list item",
    "tree item",
    "spin button",
    "slider",
}
MENUS = {"menu item", "check menu item", "radio menu item", "menu"}

MAX_NODES = 600
MAX_CONTROLS = 80
BUDGET = 3.0  # seconds
TOLERANCE = 3  # pixels a control may drift before an id counts as stale


class Unavailable(RuntimeError):
    """No accessibility information could be had."""


class Stale(RuntimeError):
    """The control an id named is gone, renamed or somewhere else."""


@dataclass(frozen=True)
class Item:
    id: str
    name: str
    role: str
    box: tuple[int, int, int, int]  # left, top, width, height on the whole screen
    bus: str
    path: str
    pid: int

    @property
    def center(self) -> tuple[int, int]:
        left, top, width, height = self.box
        return left + width // 2, top + height // 2


class Bus:
    """One short-lived connection to the accessibility bus."""

    def __init__(self) -> None:
        try:
            session = open_dbus_connection(bus="SESSION")
            try:
                reply = session.send_and_get_reply(
                    new_method_call(
                        DBusAddress("/org/a11y/bus", "org.a11y.Bus", "org.a11y.Bus"),
                        "GetAddress",
                    ),
                    timeout=2,
                )
            finally:
                session.close()
            self._conn: DBusConnection = open_dbus_connection(bus=reply.body[0])
        except Exception as error:
            raise Unavailable("The accessibility bus is not running.") from error

    def close(self) -> None:
        self._conn.close()

    def call(self, bus, path, interface, method, signature="", body=()):
        message = new_method_call(DBusAddress(path, bus, interface), method, signature, body)
        return self._conn.send_and_get_reply(message, timeout=2).body

    def pid(self, bus: str) -> int:
        return self.call(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "GetConnectionUnixProcessID",
            "s",
            (bus,),
        )[0]

    def name(self, bus: str, path: str) -> str:
        return self.call(bus, path, PROPERTIES, "Get", "ss", (ACCESSIBLE, "Name"))[0][1]

    def role(self, bus: str, path: str) -> str:
        return self.call(bus, path, ACCESSIBLE, "GetRoleName")[0]

    def children(self, bus: str, path: str) -> list[tuple[str, str]]:
        return self.call(bus, path, ACCESSIBLE, "GetChildren")[0]

    def states(self, bus: str, path: str) -> set[int]:
        words = self.call(bus, path, ACCESSIBLE, "GetState")[0]
        return {32 * i + bit for i, word in enumerate(words) for bit in range(32) if word >> bit & 1}

    def box(self, bus: str, path: str) -> tuple[int, int, int, int]:
        x, y, w, h = self.call(bus, path, COMPONENT, "GetExtents", "u", (0,))[0]
        return x, y, w, h


def _window_pid(d: display.Display, window_id: int) -> int | None:
    handle = d.create_resource_object("window", window_id)
    found = handle.get_full_property(d.intern_atom("_NET_WM_PID"), Xatom.CARDINAL)
    return int(found.value[0]) if found else None


def active_window(d: display.Display) -> tuple[int, int, tuple[int, int, int, int]]:
    """The focused window's id, process and box (left, top, width, height) on screen."""
    root = d.screen().root
    active = root.get_full_property(d.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType)
    window_id = int(active.value[0]) if active and len(active.value) else 0
    if not window_id:
        raise Unavailable("No window is focused.")
    pid = _window_pid(d, window_id)
    if pid is None:
        raise Unavailable("The focused window does not say which program it belongs to.")
    handle = d.create_resource_object("window", window_id)
    size = handle.get_geometry()
    origin = root.translate_coords(handle, 0, 0)
    return window_id, pid, (origin.x, origin.y, size.width, size.height)


def _inside(point: tuple[int, int], box: tuple[int, int, int, int]) -> bool:
    left, top, width, height = box
    return left <= point[0] < left + width and top <= point[1] < top + height


def read(d: display.Display) -> list[Item]:
    """The visible controls of the focused window, in reading order, numbered c1, c2, ..."""
    _, pid, window = active_window(d)
    bus = Bus()
    try:
        apps = [
            child
            for child in bus.children(REGISTRY, ROOT)
            if _safe(lambda: bus.pid(child[0])) == pid
        ]
        if not apps:
            raise Unavailable("This program does not share its controls with the desktop.")
        found: list[Item] = []
        seen = 0
        deadline = time.monotonic() + BUDGET
        queue = [(name, path) for app in apps for name, path in bus.children(*app)]
        while queue and seen < MAX_NODES and time.monotonic() < deadline:
            node_bus, node_path = queue.pop(0)
            seen += 1
            try:
                states = bus.states(node_bus, node_path)
                if SHOWING not in states:
                    continue  # nothing below a hidden node is visible either
                role = bus.role(node_bus, node_path)
                queue.extend(bus.children(node_bus, node_path))
                if role not in CONTROLS or ENABLED not in states:
                    continue
                box = bus.box(node_bus, node_path)
                name = bus.name(node_bus, node_path)
            except Exception:
                continue  # the program changed or went away while we looked
            if box[2] <= 0 or box[3] <= 0:
                continue
            centre = (box[0] + box[2] // 2, box[1] + box[3] // 2)
            if not (_inside(centre, window) or role in MENUS):
                continue
            found.append(Item("", name, role, box, node_bus, node_path, pid))
        found.sort(key=lambda item: (item.box[1] // 20, item.box[0]))
        return [
            Item(f"c{n}", i.name, i.role, i.box, i.bus, i.path, i.pid)
            for n, i in enumerate(found[:MAX_CONTROLS], 1)
        ]
    finally:
        bus.close()


def _safe(call):
    try:
        return call()
    except Exception:
        return None


def check(d: display.Display, item: Item) -> None:
    """Raise Stale unless the control is still there, still called the same, and not moved."""
    try:
        _, pid, _ = active_window(d)
    except Unavailable as error:
        raise Stale("The window changed.") from error
    if pid != item.pid:
        raise Stale("A different program has focus now.")
    try:
        bus = Bus()
    except Unavailable as error:
        raise Stale(str(error)) from error
    try:
        try:
            states = bus.states(item.bus, item.path)
            name = bus.name(item.bus, item.path)
            role = bus.role(item.bus, item.path)
            box = bus.box(item.bus, item.path)
        except Exception as error:
            raise Stale("That control no longer exists.") from error
    finally:
        bus.close()
    if SHOWING not in states or ENABLED not in states:
        raise Stale("That control is no longer available.")
    if name != item.name or role != item.role:
        raise Stale("That control changed.")
    if any(abs(a - b) > TOLERANCE for a, b in zip(box, item.box)):
        raise Stale("That control moved.")


def describe(items: list[Item], bounds: tuple[int, int, int, int]) -> str:
    """One line per control, with where to click as 0-1000 coordinates of the screen shown."""
    left, top, width, height = bounds
    lines = []
    for item in items:
        x, y = item.center
        label = f"'{item.name}'" if item.name else "(no name)"
        where = (
            f"x={round((x - left) * 1000 / width)}, y={round((y - top) * 1000 / height)}"
            if _inside((x, y), bounds)
            else "on another monitor"
        )
        lines.append(f"{item.id}  {item.role}  {label}  ({where})")
    return "\n".join(lines)
