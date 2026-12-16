import time

import pytest
from Xlib import X

from live_screen.control import Control, ease, glide_time
from live_screen.guard import Paused


def allow():
    pass


@pytest.fixture
def control(x11):
    control = Control((0, 0, 1280, 800))
    yield control
    control.close()


@pytest.fixture
def window(x11):
    window = x11.screen().root.create_window(
        320, 200, 640, 400, 0, x11.screen().root_depth,
        background_pixel=0xFFFFFF, override_redirect=True,
        event_mask=X.ButtonPressMask | X.ButtonReleaseMask | X.PointerMotionMask
        | X.KeyPressMask | X.KeyReleaseMask,
    )  # fmt: skip
    window.map()
    x11.sync()
    yield window
    window.destroy()
    x11.sync()


def events(d, kind):
    time.sleep(0.05)
    d.sync()
    return [e for e in (d.next_event() for _ in range(d.pending_events())) if e.type == kind]


def test_click_lands_where_asked(x11, window, control):
    control.click(500, 500, allow)
    (press,) = events(x11, X.ButtonPress)
    assert (press.root_x, press.root_y, press.detail) == (640, 400, 1)


def test_double_and_right_click(x11, window, control):
    control.click(500, 500, allow, count=2)
    presses = events(x11, X.ButtonPress)
    assert len(presses) == 2 and presses[1].time - presses[0].time < 250
    control.click(500, 500, allow, button="right")
    assert [e.detail for e in events(x11, X.ButtonPress)] == [3]


def test_scroll_direction_and_amount(x11, window, control):
    control.scroll(500, 500, 3, allow)
    assert [e.detail for e in events(x11, X.ButtonPress)] == [5, 5, 5]
    control.scroll(500, 500, -2, allow)
    assert [e.detail for e in events(x11, X.ButtonPress)] == [4, 4]


def test_pointer_glides_smoothly(x11, window, control):
    control.move(260, 500, allow)
    events(x11, X.MotionNotify)
    control.move(740, 500, allow)
    xs = [e.root_x for e in events(x11, X.MotionNotify)]
    steps = [b - a for a, b in zip(xs, xs[1:])]
    assert len(xs) > 10 and xs[-1] == 947
    assert all(s >= 0 for s in steps)
    assert max(steps) < 100
    assert steps[0] < max(steps) / 2


def test_stops_mid_move_without_clicking(x11, window, control):
    control.move(0, 0, allow)
    calls = 0

    def take_over():
        nonlocal calls
        calls += 1
        if calls > 5:
            raise Paused

    with pytest.raises(Paused):
        control.click(500, 500, take_over)
    pointer = x11.screen().root.query_pointer()
    assert 0 < pointer.root_x < 640
    assert events(x11, X.ButtonPress) == []


def test_coordinates_follow_the_monitor(x11):
    control = Control((1920, 100, 1000, 500))
    assert control.locate(0, 0) == (1920, 100)
    assert control.locate(1000, 1000) == (2919, 599)
    with pytest.raises(ValueError):
        control.locate(1001, 0)
    control.close()


def test_easing():
    assert (ease(0), ease(0.5), ease(1)) == (0, 0.5, 1)
    assert glide_time(10) < glide_time(1000) <= glide_time(9000) == 0.45
