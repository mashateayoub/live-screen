import asyncio
import base64
import io
import os
import sys
import threading

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client
from PIL import Image
from Xlib import X


def run(display, session_test, **env):
    async def main():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-c", "from live_screen.server import main; main()"],
            env=get_default_environment() | {"DISPLAY": display} | env,
        )
        with open(os.devnull, "w") as quiet:
            async with stdio_client(params, quiet) as streams:
                async with ClientSession(*streams) as session:
                    await session.initialize()
                    await session_test(session)

    asyncio.run(main())


def test_control_is_opt_in(xvfb):
    async def check(session):
        names = {t.name for t in (await session.list_tools()).tools}
        assert names == {"see_screen", "zoom_screen"}

    run(xvfb, check)


@pytest.mark.parametrize("tool", ["click", "move_pointer"])
def test_action_returns_the_screen_and_honest_result(x11, tool):
    async def check(session):
        result = await session.call_tool(tool, {"x": 500, "y": 500})
        assert not result.isError, result.content
        text, image = result.content
        assert text.text.startswith("No visible change")
        assert image.type == "image"

    run(x11.display.get_display_name(), check, LIVE_SCREEN_CONTROL="1")


def test_click_that_works_is_reported_as_a_change(x11):
    window = x11.screen().root.create_window(
        320, 200, 640, 400, 0, x11.screen().root_depth,
        background_pixel=0xFFFFFF, override_redirect=True,
        event_mask=X.ButtonPressMask,
    )  # fmt: skip
    window.map()
    x11.sync()

    def turn_green():
        x11.next_event()
        window.change_attributes(background_pixel=0x00FF00)
        window.clear_area()
        x11.sync()

    app = threading.Thread(target=turn_green, daemon=True)
    app.start()

    async def check(session):
        result = await session.call_tool("click", {"x": 500, "y": 500})
        text, image = result.content
        assert text.text.startswith("The screen changed.")
        pixels = Image.open(io.BytesIO(base64.b64decode(image.data)))
        red, green, _ = pixels.getpixel((640, 400))
        assert green > 200 and red < 60

    run(x11.display.get_display_name(), check, LIVE_SCREEN_CONTROL="1")
    app.join(2)
    window.destroy()
    x11.sync()
