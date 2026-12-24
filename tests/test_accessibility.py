import os
from dataclasses import replace
import shutil
import subprocess
import sys
import time

import pytest
from jeepney import DBusAddress, new_method_call
from jeepney.io.blocking import open_dbus_connection
from Xlib import X, Xatom, display

from live_screen import accessibility
from live_screen.privacy import Private, Privacy

SYSTEM_PYTHON = "/usr/bin/python3"
APP = os.path.join(os.path.dirname(__file__), "gtk_app.py")


def need(*programs):
    for program in programs:
        if not shutil.which(program) and not os.path.exists(program):
            if os.environ.get("CI"):
                pytest.fail(f"{program} is required in CI")
            pytest.skip(f"{program} is needed for accessibility tests")


@pytest.fixture(scope="module")
def session_bus():
    need("dbus-daemon", SYSTEM_PYTHON)
    bus = subprocess.Popen(
        ["dbus-daemon", "--session", "--nofork", "--print-address"],
        stdout=subprocess.PIPE,
        text=True,
    )
    address = bus.stdout.readline().strip()
    yield address
    bus.terminate()
    bus.wait()


@pytest.fixture
def window(x11, session_bus, monkeypatch, tmp_path):
    """The GTK test window on a private session bus, with accessibility switched on."""
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", session_bus)
    session = open_dbus_connection(bus="SESSION")
    try:
        bus = DBusAddress("/org/a11y/bus", "org.a11y.Bus", "org.freedesktop.DBus.Properties")
        session.send_and_get_reply(
            new_method_call(bus, "Set", "ssv", ("org.a11y.Status", "IsEnabled", ("b", True))),
            timeout=10,
        )
    except Exception:
        pytest.skip("No accessibility bus on this machine")
    finally:
        session.close()
    wake = accessibility.Bus()  # starts the registry the window will announce itself to
    wake.children(accessibility.REGISTRY, accessibility.ROOT)
    wake.close()
    marker = tmp_path / "saved"
    app = subprocess.Popen(
        [SYSTEM_PYTHON, APP, str(marker)],
        env={**os.environ, "NO_AT_BRIDGE": "0", "GTK_A11Y": "atspi"},
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 10
    root = x11.screen().root
    found = None
    while time.monotonic() < deadline and not found:
        for child in root.query_tree().children:
            title = child.get_wm_name()
            if title == "Controls Test":
                found = child
        time.sleep(0.1)
    if not found:
        app.kill()
        pytest.fail("The GTK window did not appear")
    root.change_property(x11.intern_atom("_NET_ACTIVE_WINDOW"), Xatom.WINDOW, 32, [found.id])
    x11.sync()
    time.sleep(1)  # let the accessibility bridge register
    yield marker
    root.delete_property(x11.intern_atom("_NET_ACTIVE_WINDOW"))
    app.terminate()
    app.wait()


def test_lists_named_controls_of_the_focused_window(x11, window):
    items = accessibility.read(x11)
    names = {(i.role, i.name) for i in items}
    assert ("push button", "Save") in names
    assert any(i.role == "text" for i in items)  # the entry
    assert ("push button", "Disabled") not in names  # cannot be pressed
    assert [i.id for i in items] == [f"c{n}" for n in range(1, len(items) + 1)]
    save = next(i for i in items if i.name == "Save")
    assert save.box[:2] == (100, 100)


def test_description_gives_click_coordinates(x11, window):
    text = accessibility.describe(accessibility.read(x11), (0, 0, 1280, 800))
    assert "push button  'Save'  (x=195, y=146)" in text  # centre (250, 117) of 1280x800


def test_a_control_that_is_unchanged_passes_the_check(x11, window):
    save = next(i for i in accessibility.read(x11) if i.name == "Save")
    accessibility.check(x11, save)


def test_a_renamed_or_moved_control_is_stale(x11, window):
    save = next(i for i in accessibility.read(x11) if i.name == "Save")
    with pytest.raises(accessibility.Stale):
        accessibility.check(x11, replace(save, name="Discard"))
    with pytest.raises(accessibility.Stale):
        accessibility.check(x11, replace(save, box=(400, 300, 300, 34)))
    with pytest.raises(accessibility.Stale):
        accessibility.check(x11, replace(save, path="/org/a11y/atspi/accessible/99999"))


def test_controls_of_the_programs_other_windows_are_left_out(x11, window):
    assert "Secret" not in {i.name for i in accessibility.read(x11)}


def test_another_window_of_the_same_program_makes_the_id_stale(x11, window):
    save = next(i for i in accessibility.read(x11) if i.name == "Save")
    root = x11.screen().root
    sibling = next(c for c in root.query_tree().children if c.get_wm_name() == "Sibling")
    root.change_property(x11.intern_atom("_NET_ACTIVE_WINDOW"), Xatom.WINDOW, 32, [sibling.id])
    x11.sync()
    with pytest.raises(accessibility.Stale, match="different window"):
        accessibility.check(x11, save)


def test_a_hidden_window_is_not_read(x11, window):
    with pytest.raises(Private):
        accessibility.read(x11, Privacy(["controls test"]))
    assert accessibility.read(x11, Privacy(["banking"]))  # other words don't block it


def test_focus_moving_while_reading_discards_the_controls(x11, window, monkeypatch):
    real = accessibility.active_window
    calls = []

    def moved_on(d):
        window_id, pid, box = real(d)
        calls.append(1)
        return (window_id if len(calls) == 1 else window_id + 1), pid, box

    monkeypatch.setattr(accessibility, "active_window", moved_on)
    with pytest.raises(accessibility.Unavailable, match="changed while"):
        accessibility.read(x11)


def test_picking_the_focused_window_refuses_to_guess():
    box = (100, 100, 300, 200)
    active = {accessibility.ACTIVE}
    pick = accessibility.pick_frame
    assert pick([("a", "Doc", box, set()), ("b", "Bank", box, set())], "Doc", box) == "a"
    assert pick([("a", "Doc", box, set()), ("b", "Doc", box, set())], "Doc", box) is None
    assert pick([("a", "Doc", box, set()), ("b", "Doc", box, active)], "Doc", box) == "b"
    assert pick([("a", "Other", (600, 400, 300, 200), active)], "Doc", box) is None
    assert pick([("a", "Other", (100, 80, 300, 220), set())], "Doc", box) == "a"


def test_a_window_without_accessibility_support_says_so(x11, window):
    root = x11.screen().root
    plain = root.create_window(0, 0, 200, 200, 0, root.get_geometry().depth)
    plain.change_property(
        x11.intern_atom("_NET_WM_PID"), Xatom.CARDINAL, 32, [os.getpid()]
    )
    plain.map()
    root.change_property(x11.intern_atom("_NET_ACTIVE_WINDOW"), Xatom.WINDOW, 32, [plain.id])
    x11.sync()
    with pytest.raises(accessibility.Unavailable, match="does not share"):
        accessibility.read(x11)
    plain.destroy()


def test_no_focused_window_is_unavailable(x11, window):
    x11.screen().root.delete_property(x11.intern_atom("_NET_ACTIVE_WINDOW"))
    x11.sync()
    with pytest.raises(accessibility.Unavailable):
        accessibility.read(x11)


def test_agent_lists_controls_then_clicks_one_by_id(x11, window, session_bus):
    import asyncio

    from test_server import run

    async def check(session):
        listed = await session.call_tool("list_controls", {})
        text = listed.content[0].text
        save = next(l.split()[0] for l in text.splitlines() if "'Save'" in l)
        result = await session.call_tool("click_control", {"id": save})
        assert not result.isError, result.content
        for _ in range(20):
            if window.exists():
                break
            await asyncio.sleep(0.1)
        assert window.exists()  # the real Save button ran
        again = await session.call_tool("click_control", {"id": "c99"})
        assert "list_controls again" in again.content[0].text

    run(
        x11.display.get_display_name(),
        check,
        LIVE_SCREEN_CONTROL="1",
        DBUS_SESSION_BUS_ADDRESS=session_bus,
    )


def test_stale_id_is_refused_by_the_tool(x11, window, session_bus):
    from test_server import run

    async def check(session):
        listed = await session.call_tool("list_controls", {})
        save = next(l.split()[0] for l in listed.content[0].text.splitlines() if "'Save'" in l)
        # Move the window out from under the listing.
        other = display.Display(x11.display.get_display_name())
        root = other.screen().root
        for child in root.query_tree().children:
            if child.get_wm_name() == "Controls Test":
                child.configure(x=500, y=400)
        other.sync()
        other.close()
        await asyncio.sleep(0.5)
        result = await session.call_tool("click_control", {"id": save})
        assert "moved" in result.content[0].text
        assert not window.exists()  # nothing was clicked

    import asyncio

    run(
        x11.display.get_display_name(),
        check,
        LIVE_SCREEN_CONTROL="1",
        DBUS_SESSION_BUS_ADDRESS=session_bus,
    )


def test_a_control_that_changes_under_the_pointer_is_not_pressed(x11, window, session_bus):
    import asyncio

    from test_server import run

    async def check(session):
        listed = await session.call_tool("list_controls", {})
        shifty = next(
            l.split()[0] for l in listed.content[0].text.splitlines() if "'Shifty'" in l
        )
        result = await session.call_tool("click_control", {"id": shifty})
        assert "changed" in result.content[0].text
        await asyncio.sleep(0.3)
        assert not window.with_name(window.name + ".shifty").exists()

    run(
        x11.display.get_display_name(),
        check,
        LIVE_SCREEN_CONTROL="1",
        DBUS_SESSION_BUS_ADDRESS=session_bus,
    )


def test_the_badge_is_up_before_labels_are_read(x11, monkeypatch):
    import asyncio

    from live_screen import server

    events = []
    monkeypatch.setattr(server, "look", lambda: events.append("badge"))
    monkeypatch.setattr(accessibility, "read", lambda d, privacy: events.append("read") or [])
    asyncio.run(server.list_controls())
    assert events == ["badge", "read"]
