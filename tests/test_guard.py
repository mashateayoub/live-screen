import os
import subprocess
import sys
import threading
import time

import pytest
from Xlib import X
from Xlib.ext import xtest

from live_screen.guard import (
    CAPTION,
    CONTROL,
    IDLE,
    LISTENING,
    PAUSED,
    PAUSED_LISTENING,
    SIZE,
    WATCHING,
    Guard,
    Paused,
    caption_area,
    captions,
)
from live_screen.screen import LiveScreen


def physical(name):
    """Treat no device as simulated, so XTEST input counts as a person."""
    return False


@pytest.fixture
def make_guard(x11):
    guards = []

    def make(**options):
        guards.append(Guard(**options))
        return guards[-1]

    yield make
    for guard in guards:
        guard.close()


def move(d, times=5):
    for i in range(times):
        xtest.fake_input(d, X.MotionNotify, x=200 + i * 5, y=200)
        d.sync()
        time.sleep(0.005)


def click(d, x, y):
    xtest.fake_input(d, X.MotionNotify, x=x, y=y)
    xtest.fake_input(d, X.ButtonPress, 1)
    xtest.fake_input(d, X.ButtonRelease, 1)
    d.sync()


def wait_for(condition):
    deadline = time.monotonic() + 2
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def take_over(guard, d):
    with pytest.raises(Paused), guard.action() as check:
        move(d)
        wait_for(lambda: guard.state == PAUSED)
        check()


def test_simulated_input_does_not_pause(x11, make_guard):
    guard = make_guard()
    with guard.action() as check:
        move(x11)
        click(x11, 300, 300)
        time.sleep(0.1)
        check()


def test_physical_input_pauses_until_the_badge_is_clicked(x11, make_guard):
    guard = make_guard(simulated=physical)
    take_over(guard, x11)
    with pytest.raises(Paused), guard.action():
        pass
    click(x11, 300, 300)
    time.sleep(0.1)
    assert guard.state == PAUSED
    x, y = guard.badge_position
    click(x11, x + 10, y + 10)
    wait_for(lambda: guard.state != PAUSED)
    with guard.action() as check:
        check()


def test_the_agent_cannot_click_resume(x11, make_guard):
    guard = make_guard()
    guard.show()
    guard._paused = True
    guard.show()
    x, y = guard.badge_position
    click(x11, x + 10, y + 10)
    time.sleep(0.1)
    assert guard.state == PAUSED


def test_escape_pauses_between_actions(x11, make_guard):
    guard = make_guard(watching=lambda: True, simulated=physical)
    with guard.action():
        pass
    move(x11)
    time.sleep(0.1)
    assert guard.state == CONTROL
    escape = x11.keysym_to_keycode(0xFF1B)
    xtest.fake_input(x11, X.KeyPress, escape)
    xtest.fake_input(x11, X.KeyRelease, escape)
    x11.sync()
    wait_for(lambda: guard.state == PAUSED)


def test_action_waits_for_the_user_to_finish(x11, make_guard):
    guard = make_guard(simulated=physical)
    guard.show()
    move(x11)
    time.sleep(0.05)
    start = time.monotonic()
    with guard.action():
        assert time.monotonic() - start > 0.15


def test_badge_follows_capture(x11, make_guard):
    live = LiveScreen(idle=0.2)
    guard = make_guard(watching=lambda: live.running)
    live.start()
    guard.show()
    x, y = guard.badge_position
    before = live.read()
    assert guard.state == WATCHING
    assert before.image.getpixel((x + 3, y + 3)) == (0x1F, 0x5F, 0xBF)
    wait_for(lambda: guard.state == IDLE)
    guard.show()
    assert live.read().image.getpixel((x + 3, y + 3)) == (0, 0, 0)


def test_no_display_fails_closed(monkeypatch):
    monkeypatch.setenv("DISPLAY", ":987")
    with pytest.raises(RuntimeError, match="Stop control unavailable"):
        with Guard().action():
            pytest.fail("acted without a stop control")


def test_one_action_at_a_time(x11, make_guard):
    guard = make_guard()
    entered, leave = threading.Event(), threading.Event()

    def hold():
        with guard.action():
            entered.set()
            leave.wait(2)

    thread = threading.Thread(target=hold)
    thread.start()
    entered.wait(2)
    with pytest.raises(RuntimeError, match="still running"):
        with guard.action():
            pass
    leave.set()
    thread.join()


def test_badge_stays_on_the_monitor_the_agent_sees(x11, make_guard):
    guard = make_guard(area=lambda: (100, 50, 600, 400))
    guard.show()
    x, y = guard.badge_position
    assert 100 <= x and x + 300 <= 700
    assert 50 <= y and y + 28 <= 450


def test_badge_corner_is_on_a_real_monitor(monkeypatch):
    import mss

    from live_screen import guard

    class Fake:
        monitors = [
            {"left": 0, "top": 0, "width": 3840, "height": 1440},  # the whole desktop
            {"left": 0, "top": 0, "width": 1920, "height": 1440},
            {"left": 1920, "top": 0, "width": 1920, "height": 1080},
        ]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(mss, "MSS", Fake)
    left, top, width, height = guard._corner_monitor()
    x, y = guard.badge_position((left, top, width, height))
    assert 1920 <= x and x + guard.SIZE[0] <= 3840 and y + guard.SIZE[1] <= 1080


def test_badge_says_when_it_is_listening(x11, make_guard):
    guard = make_guard()
    with guard.listening():
        assert guard.state == LISTENING
    wait_for(lambda: guard.state == IDLE)


def test_badge_keeps_saying_it_listens_while_a_second_listener_leaves(x11, make_guard):
    guard = make_guard()
    with guard.listening():
        with guard.listening():
            pass
        assert guard.state == LISTENING


def test_badge_shows_listening_while_paused_and_can_still_resume(x11, make_guard):
    guard = make_guard(simulated=physical)
    take_over(guard, x11)
    wait_for(lambda: guard.state == PAUSED)
    with guard.listening():
        assert guard.state == PAUSED_LISTENING
        x, y = guard.badge_position
        click(x11, x + 10, y + 10)
        wait_for(lambda: guard.state == LISTENING)


def caption_pixels(d, guard):
    x, y, width, height = caption_area(guard.badge_position)
    assert (width, height) == CAPTION
    raw = d.screen().root.get_image(x, y, width, height, X.ZPixmap, 0xFFFFFFFF).data
    return raw[2], raw[1], raw[0]


def test_your_words_show_above_the_badge_while_it_listens(x11, make_guard):
    guard = make_guard()
    with guard.listening():
        assert captions(x11) == []
        guard.caption("I see", "a red butt")
        wait_for(lambda: caption_pixels(x11, guard) == (0x20, 0x20, 0x20))
        left, top, width, height = caption_area(guard.badge_position)
        assert captions(x11) == [(left, top, left + width, top + height)]
    wait_for(lambda: captions(x11) == [])
    assert caption_pixels(x11, guard) == (0, 0, 0)


def test_long_words_keep_their_end(x11):
    from live_screen.guard import Caption

    caption = Caption(x11)
    caption.words = ("one two three four " * 20, "the very end")
    lines = caption._lines()
    assert len(lines) == 2 and lines[-1][-1] == ("end", False)
    assert all(sum(caption._font.getlength(w + " ") for w, _ in line) <= CAPTION[0] - 20 for line in lines)


@pytest.fixture
def watching(x11, monkeypatch):
    """The server as an agent uses it, with live text on, looking at a white screen."""
    from live_screen import server

    root = x11.screen().root
    white = root.create_window(
        0, 0, 1280, 800, 0, x11.screen().root_depth, override_redirect=True, background_pixel=0xFFFFFF
    )
    white.map()
    x11.sync()
    guard = Guard(watching=lambda: server.screen.running, area=lambda: (0, 0, 1280, 800))
    monkeypatch.setattr(server, "guard", guard)
    yield server
    server.screen.switch()
    guard.close()
    white.destroy()
    x11.sync()


def caption_in(image, guard):
    x, y, width, height = caption_area(guard.badge_position)
    return image.crop((x, y, x + width, y + height)).getextrema()


BLACK, WHITE = ((0, 0),) * 3, ((255, 255),) * 3


def test_the_agent_never_gets_a_picture_of_your_words(x11, watching):
    guard = watching.guard
    with guard.listening():
        guard.caption("my secret", "words")
        wait_for(lambda: caption_pixels(x11, guard) == (0x20, 0x20, 0x20))
        time.sleep(0.2)  # the next picture
        image = watching.look().image
        assert caption_in(image, guard) == BLACK
        x, y = guard.badge_position
        assert image.getpixel((x + 5, y + 10)) == (0x1E, 0x7A, 0x46)  # the badge does show
    wait_for(lambda: caption_pixels(x11, guard) == (255, 255, 255))
    time.sleep(0.2)
    assert caption_in(watching.look().image, guard) == BLACK  # the desktop may be late to remove it
    wait_for(lambda: caption_in(watching.look().image, guard) == WHITE)


def test_your_words_coming_and_going_is_not_a_change_of_the_screen(x11, watching):
    guard = watching.guard
    before = watching.look().version
    with guard.listening():
        guard.caption("click", "the button")
        wait_for(lambda: caption_in(watching.look().image, guard) == BLACK)
        assert watching.look().version == before
    wait_for(lambda: caption_in(watching.look().image, guard) == WHITE)
    assert watching.look().version == before


def test_another_agents_live_screen_does_not_get_your_words_either(x11, watching, xvfb):
    """Each session has a live-screen of its own, and only one of them is talking."""
    program = """
import sys, time
from live_screen.guard import Guard
guard = Guard(area=lambda: (0, 0, 1280, 800))
with guard.listening():
    guard.caption("not for", "you")
    print("shown", flush=True)
    sys.stdin.readline()
"""
    other = subprocess.Popen(
        [sys.executable, "-c", program], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        env=os.environ | {"DISPLAY": xvfb},
    )  # fmt: skip
    try:
        assert other.stdout.readline() == "shown\n"
        watching.look()
        guard = watching.guard
        wait_for(lambda: caption_pixels(x11, guard) == (0x20, 0x20, 0x20))
        time.sleep(0.2)
        assert caption_in(watching.look().image, guard) == BLACK
        other.kill()  # it can't say goodbye
        other.wait()
        wait_for(lambda: caption_in(watching.look().image, guard) == WHITE)
    finally:
        other.kill()
        other.wait()


def test_another_agents_words_are_not_a_change_of_the_screen(x11, watching, xvfb):
    """This session may have no live text of its own."""
    program = """
import sys
from live_screen.guard import Guard
guard = Guard(area=lambda: (0, 0, 1280, 800))
with guard.listening():
    guard.caption("not for", "you")
    print("shown", flush=True)
    sys.stdin.readline()
"""
    before = watching.look().version
    other = subprocess.Popen(
        [sys.executable, "-c", program], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        env=os.environ | {"DISPLAY": xvfb},
    )  # fmt: skip
    try:
        assert other.stdout.readline() == "shown\n"
        guard = watching.guard
        wait_for(lambda: caption_in(watching.look().image, guard) == BLACK)
        # Its badge is where ours is, so the words are all that could differ.
        assert watching.look().version == before
        other.stdin.close()
        other.wait(5)
        wait_for(lambda: caption_in(watching.look().image, guard) == WHITE)
        time.sleep(0.2)
        assert watching.look().version == before
    finally:
        other.kill()
        other.wait()
