import threading
import time

import pytest
from Xlib import X
from Xlib.ext import xtest

from live_screen.guard import CONTROL, IDLE, LISTENING, PAUSED, PAUSED_LISTENING, WATCHING, Guard, Paused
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
