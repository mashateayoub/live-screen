import threading
import time

import mss
import pytest
from PIL import Image, ImageDraw

from live_screen import guard, screen
from live_screen.screen import LiveScreen, changed, crop, thumbnail


class FakeScreen:
    def __init__(self):
        self.image = Image.new("RGB", (1920, 1080), "white")
        self.grabs = 0

    def make(self):
        def grab():
            self.grabs += 1
            return self.image.copy()

        return grab

    def draw(self, box, color="black"):
        image = self.image.copy()
        ImageDraw.Draw(image).rectangle(box, fill=color)
        self.image = image


@pytest.fixture
def fake():
    return FakeScreen()


@pytest.fixture
def live(fake):
    return LiveScreen(fake.make, fps=100, idle=0.2)


def test_caret_is_noise_but_a_word_is_a_change(fake):
    blank = thumbnail(fake.image)
    fake.draw((600, 500, 601, 516))
    assert not changed(blank, thumbnail(fake.image))
    fake.draw((600, 500, 660, 516))
    assert changed(blank, thumbnail(fake.image))


def test_read_returns_what_is_on_screen_now(fake, live):
    live.read()
    fake.draw((0, 0, 1919, 1079), "red")
    assert live.read().image.getpixel((5, 5)) == (255, 0, 0)


def test_small_change_updates_image_without_a_new_version(fake, live):
    first = live.read()
    fake.draw((600, 500, 601, 516))
    second = live.read()
    assert second.version == first.version
    assert second.image.getpixel((600, 505)) == (0, 0, 0)


def test_small_changes_accumulate(fake, live):
    version = live.read().version
    for x in range(600, 700, 4):
        fake.draw((x, 500, x + 1, 516))
        live.read()
    assert live.read().version > version


def test_waits_for_change_and_times_out_without_one(fake, live):
    version = live.read().version
    assert live.read(since=version, timeout=0.1) is None
    threading.Timer(0.1, fake.draw, [(0, 0, 900, 900)]).start()
    assert live.read(since=version, timeout=2).version == version + 1


def test_stops_when_idle_and_restarts_fresh(fake, live):
    live.read()
    time.sleep(0.4)
    assert not live.running
    grabs = fake.grabs
    time.sleep(0.1)
    assert fake.grabs == grabs
    fake.draw((0, 0, 1919, 1079), "blue")
    assert live.read().image.getpixel((5, 5)) == (0, 0, 255)


def test_waiting_longer_than_idle_keeps_capturing(fake, live):
    version = live.read().version
    threading.Timer(0.5, fake.draw, [(0, 0, 900, 900)]).start()
    assert live.read(since=version, timeout=2) is not None


def test_capture_errors_reach_the_caller_and_can_recover(fake):
    fail = [True]

    def make():
        if fail[0]:
            raise OSError("no display")
        return fake.make()

    live = LiveScreen(make)
    with pytest.raises(RuntimeError, match="no display"):
        live.read()
    fail[0] = False
    assert live.read().version == 1


def test_crop_uses_relative_coordinates(fake):
    assert crop(fake.image, 500, 0, 500, 1000).size == (960, 1080)
    assert crop(fake.image, 900, 900, 500, 500).size == (192, 108)
    with pytest.raises(ValueError):
        crop(fake.image, 1000, 0, 10, 10)


def test_our_badge_appearing_is_not_a_change(fake):
    region = (1500, 960, 300, 28)  # left, top, width, height
    before = thumbnail(fake.image, region)
    fake.draw((1500, 960, 1800, 988), "#1f5fbf")
    assert not changed(before, thumbnail(fake.image, region))
    assert changed(thumbnail(Image.new("RGB", (1920, 1080), "white")), thumbnail(fake.image))


def test_badge_does_not_bump_the_version(fake):
    region = (1500, 960, 300, 28)
    live = LiveScreen(fake.make, fps=100, idle=5, ignore=lambda: region)
    first = live.read()
    fake.draw((1500, 960, 1800, 988), "#1f5fbf")
    time.sleep(0.1)
    assert live.read().version == first.version
    fake.draw((0, 0, 900, 500), "red")  # a real change still counts
    assert live.read().version > first.version


def test_every_x_connection_is_opened_under_the_lock(monkeypatch):
    """Two first connections at once corrupt memory in libXau (#24)."""
    opened = []

    class Session:
        monitors = [{}, {"left": 0, "top": 0, "width": 800, "height": 600}]

        def __init__(self):
            opened.append(screen._CONNECT.locked())

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def close(self):
            pass

    monkeypatch.setattr(mss, "MSS", Session)

    screen.monitor_bounds(1)
    screen.mss_grabber(1)
    guard._corner_monitor()

    assert opened == [True, True, True]


def closable(fake, closed):
    def make():
        grab = fake.make()
        grab.close = closed.set
        return grab

    return make


def test_grabber_is_closed_when_capture_goes_idle(fake):
    closed = threading.Event()
    LiveScreen(closable(fake, closed), fps=100, idle=0.05).read()
    assert closed.wait(2)


def test_grabber_is_closed_when_a_grab_fails():
    closed = threading.Event()

    def make():
        def grab():
            raise OSError("display went away")

        grab.close = closed.set
        return grab

    with pytest.raises(RuntimeError, match="display went away"):
        LiveScreen(make).read()
    assert closed.wait(2)


def test_switching_closes_the_old_grabber_and_reads_from_the_new_one():
    screens = [FakeScreen(), FakeScreen()]
    screens[1].draw((0, 0, 1919, 1079), "red")
    current, closed = [0], threading.Event()

    def make():
        which = current[0]
        grab = screens[which].make()
        if which == 0:
            grab.close = closed.set
        return grab

    live = LiveScreen(make, fps=100, idle=5)
    first = live.read()
    current[0] = 1
    live.switch()
    second = live.read()

    assert second.image.getpixel((5, 5)) == (255, 0, 0)
    assert second.version > first.version
    assert closed.wait(2)


def test_a_slow_capture_is_waited_for_however_short_the_timeout():
    """The timeout is for a change to happen, not for taking the picture."""

    def slow():
        time.sleep(0.6)  # such as while a hidden window is moving
        return Image.new("RGB", (64, 64), "white")

    screen = LiveScreen(lambda: slow)
    first = screen.read()
    time.sleep(0.1)  # the next capture is under way, so it is too old to use
    assert screen.read(since=first.version, timeout=0.2) is None  # no change, and no error


def test_covering_something_up_is_not_a_change_but_the_rest_still_counts():
    screen, covered = Image.new("RGB", (1920, 1080), "white"), []

    def grab():
        image = screen.copy()
        for left, top, width, height in covered:
            image.paste((0, 0, 0), (left, top, left + width, top + height))
        image.info["covered"] = list(covered)
        return image

    live = LiveScreen(lambda: grab, fps=100, idle=5)
    version = live.read().version
    area = (1400, 900, 460, 48)
    covered.append(area)
    assert live.read().version == version
    screen.paste((0, 0, 0), (100, 100, 700, 500))  # a real change, while covered
    assert live.read().version == version + 1
    covered.clear()
    assert live.read().version == version + 1
    screen.paste((0, 0, 0), (1400, 900, 1860, 948))  # where the cover was
    assert live.read().version == version + 2
