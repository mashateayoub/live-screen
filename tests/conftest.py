"""Run X11 tests on a private virtual display, never on the real desktop."""

import os
import shutil
import subprocess

import pytest
from Xlib import display


@pytest.fixture(scope="session")
def xvfb():
    if not shutil.which("Xvfb"):
        if os.environ.get("CI"):
            pytest.fail("Xvfb is required in CI")
        pytest.skip("Install xvfb to run X11 tests")
    read, write = os.pipe()
    server = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write), "-screen", "0", "1280x800x24", "-noreset"],
        pass_fds=[write],
        stderr=subprocess.DEVNULL,
    )
    os.close(write)
    with os.fdopen(read) as pipe:
        number = pipe.readline().strip()
    if not number:
        pytest.fail("Xvfb did not start")
    yield f":{number}"
    server.terminate()
    server.wait()


@pytest.fixture
def x11(xvfb, monkeypatch):
    """Point DISPLAY at the virtual display and return a connection to it."""
    monkeypatch.setenv("DISPLAY", xvfb)
    connection = display.Display(xvfb)
    yield connection
    connection.close()
