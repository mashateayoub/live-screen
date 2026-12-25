"""Two monitors on one virtual display (#16)."""

import base64
import functools
import io
import os
import shutil
import subprocess
import threading

import anyio
import pytest
from PIL import Image
from Xlib import X, Xatom, display

from live_screen.screen import Frame
from test_server import run
from test_windows import make_window

RED, BLUE = 0xFF0000, 0x0000FF


@pytest.fixture
def monitors(monkeypatch):
    """A red 800x600 monitor with a smaller blue 640x480 one to its right."""
    if not shutil.which("Xvfb") or not shutil.which("xrandr"):
        if os.environ.get("CI"):
            pytest.fail("Xvfb and xrandr are required in CI")
        pytest.skip("Install xvfb and x11-xserver-utils to run monitor tests")
    read, write = os.pipe()
    server = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write), "-screen", "0", "1600x600x24", "-noreset"],
        pass_fds=[write],
        stderr=subprocess.DEVNULL,
    )
    os.close(write)
    with os.fdopen(read) as pipe:
        name = f":{pipe.readline().strip()}"
    monkeypatch.setenv("DISPLAY", name)
    for monitor in (["left", "800/200x600/150+0+0", "screen"], ["right", "640/160x480/120+800+0", "none"]):
        subprocess.run(["xrandr", "--setmonitor", *monitor], check=True)
    d = display.Display(name)
    for x, width, height, colour in ((0, 800, 600, RED), (800, 640, 480, BLUE)):
        window = d.screen().root.create_window(
            x, 0, width, height, 0, d.screen().root_depth,
            background_pixel=colour, override_redirect=True,
        )  # fmt: skip
        window.map()
    d.sync()
    yield d
    d.close()
    server.terminate()
    server.wait()


def picture(result) -> Image.Image:
    assert not result.isError, result.content
    data = base64.b64decode(result.content[1].data)
    return Image.open(io.BytesIO(data)).convert("RGB")


def near(pixel, colour) -> bool:
    wanted = colour.to_bytes(3, "big")
    return all(abs(a - b) < 40 for a, b in zip(pixel, wanted))


def version(result) -> int:
    return int(result.content[0].text.split()[-1])


def test_view_input_and_badge_follow_the_chosen_monitor(monitors):
    root = monitors.screen().root

    async def check(session):
        listed = (await session.call_tool("list_monitors", {})).content[0].text
        assert "1: 800x600" in listed.splitlines()[0]
        assert "(current)" in listed.splitlines()[0]
        assert "2: 640x480" in listed.splitlines()[1]

        first = await session.call_tool("see_screen", {})
        assert picture(first).size == (800, 600)
        assert near(picture(first).getpixel((100, 100)), RED)

        second = await session.call_tool("see_screen", {"monitor": 2})
        assert picture(second).size == (640, 480)
        assert near(picture(second).getpixel((100, 100)), BLUE)
        assert version(second) > version(first)

        zoomed = await session.call_tool(
            "zoom_screen", {"x": 0, "y": 0, "width": 500, "height": 500}
        )
        assert near(picture(zoomed).getpixel((100, 100)), BLUE)

        await session.call_tool("click", {"x": 500, "y": 500})
        at = root.query_pointer()
        assert (at.root_x, at.root_y) == (1120, 240)

        badges = [w for w in root.query_tree().children if w.get_wm_name() == "live-screen"]
        assert len(badges) == 1
        where = root.translate_coords(badges[0], 0, 0)
        assert 800 <= where.x < 1440 and where.y < 480

        wrong = await session.call_tool("see_screen", {"monitor": 3})
        assert wrong.isError and "Monitor 3 not found" in wrong.content[0].text
        assert picture(await session.call_tool("see_screen", {})).size == (640, 480)

    run(monitors.get_display_name(), check, LIVE_SCREEN_CONTROL="1")


def test_hidden_window_stays_black_after_switching(monitors):
    root = monitors.screen().root
    bank = make_window(monitors, "Online Banking - Brave", "Brave-browser")
    bank.configure(x=900, y=100, width=200, height=200)
    bank.map()
    root.change_property(
        monitors.intern_atom("_NET_CLIENT_LIST"), Xatom.WINDOW, 32, [bank.id]
    )
    root.change_property(
        monitors.intern_atom("_NET_CURRENT_DESKTOP"), Xatom.CARDINAL, 32, [0]
    )
    bank.configure(stack_mode=X.Above)
    monitors.sync()

    async def check(session):
        image = picture(await session.call_tool("see_screen", {"monitor": 2}))
        assert image.getpixel((200, 200)) == (0, 0, 0)  # (1000, 200) on the desktop
        assert near(image.getpixel((500, 400)), BLUE)

    run(monitors.get_display_name(), check, LIVE_SCREEN_HIDE="banking")


def test_switching_waits_for_a_running_action(monitors):
    from live_screen import server

    switched = threading.Event()

    def switch():
        server.use_monitor(2)
        switched.set()

    try:
        with server.view_lock:  # what act() holds while it moves and clicks
            threading.Thread(target=switch, daemon=True).start()
            assert not switched.wait(0.3)
        assert switched.wait(5)
    finally:
        server.use_monitor(1)


def test_every_picture_says_which_monitor_it_shows(monitors):
    async def check(session):
        first = (await session.call_tool("see_screen", {})).content[0].text
        assert "monitor 1 of 2" in first and "see_screen(monitor=2)" in first

        second = await session.call_tool("see_screen", {"monitor": 2})
        assert "monitor 2 of 2" in second.content[0].text
        assert "see_screen(monitor=1)" in second.content[0].text

        zoomed = await session.call_tool(
            "zoom_screen", {"x": 0, "y": 0, "width": 500, "height": 500}
        )
        assert "monitor 2 of 2" in zoomed.content[0].text
        acted = await session.call_tool("move_pointer", {"x": 500, "y": 500})
        assert "monitor 2 of 2" in acted.content[0].text

    run(monitors.get_display_name(), check, LIVE_SCREEN_CONTROL="1")


def test_window_list_says_which_monitor_each_window_is_on(monitors):
    root = monitors.screen().root
    made = []
    for x, title, app, minimized in (
        (100, "notes.txt - gedit", "Gedit", False),
        (900, "Liked Songs", "Spotify", False),
        (950, "Docs - Brave", "Brave-browser", True),
    ):
        window = make_window(monitors, title, app, hidden=minimized)
        window.configure(x=x, y=100)
        made.append(window)
    root.change_property(
        monitors.intern_atom("_NET_CLIENT_LIST"), Xatom.WINDOW, 32, [w.id for w in made]
    )
    monitors.sync()

    async def check(session):
        listed = (await session.call_tool("list_windows", {})).content[0].text
        entries = listed.split("; ")
        assert entries[0].endswith("(monitor 1)")
        assert entries[1].endswith("(monitor 2)")
        assert entries[2].endswith("(minimized, monitor 2)")

    run(monitors.get_display_name(), check, LIVE_SCREEN_CONTROL="1")


def fake_picture(server, version=1):
    """A frame the size of whichever monitor is being watched."""
    return Frame(Image.new("RGB", server.bounds()[2:]), version)


def seen(result) -> tuple[str, tuple[int, int]]:
    title, image = result
    return title, Image.open(io.BytesIO(image.data)).size


def test_requested_monitor_cannot_be_switched_before_it_is_read(monitors, monkeypatch):
    from live_screen import server

    def look(since=0, timeout=5):
        other = threading.Thread(target=server.use_monitor, args=(1,), daemon=True)
        other.start()  # another call asks for monitor 1 while this one reads
        other.join(0.3)
        return fake_picture(server)

    monkeypatch.setattr(server, "look", look)
    try:
        title, size = seen(anyio.run(functools.partial(server.see_screen, monitor=2)))
        assert "monitor 2 of 2" in title and size == (640, 480)
    finally:
        server.use_monitor(1)


def test_picture_is_named_correctly_if_the_monitor_changes_while_reading(monitors, monkeypatch):
    from live_screen import server

    switched = []

    def look(since=0, timeout=5):
        frame = fake_picture(server)
        if not switched:
            switched.append(True)
            server.use_monitor(2)  # another call switches just after this capture
        return frame

    monkeypatch.setattr(server, "look", look)
    try:
        title, size = seen(anyio.run(server.see_screen))
        assert "monitor 2 of 2" in title and size == (640, 480)
    finally:
        server.use_monitor(1)


@pytest.mark.parametrize("between", [None, "list_controls"])
def test_a_monitor_that_changes_shape_is_followed(monitors, between):
    async def check(session):
        assert picture(await session.call_tool("see_screen", {"monitor": 2})).size == (640, 480)
        name = monitors.get_display_name()
        for command in (["--delmonitor", "right"], ["--setmonitor", "right", "400/100x300/75+900+50", "none"]):
            subprocess.run(["xrandr", "-d", name, *command], check=True)

        if between:  # notices the change, but shows the agent no picture
            await session.call_tool(between, {})
        # The agent aimed at the old picture, so this would land somewhere else.
        refused = await session.call_tool("click", {"x": 500, "y": 500})
        assert refused.isError and "changed" in refused.content[0].text
        assert picture(await session.call_tool("see_screen", {})).size == (400, 300)
        assert not (await session.call_tool("move_pointer", {"x": 500, "y": 500})).isError
        at = monitors.screen().root.query_pointer()
        assert (at.root_x, at.root_y) == (900 + 200, 50 + 150)

    run(monitors.get_display_name(), check, LIVE_SCREEN_CONTROL="1")
