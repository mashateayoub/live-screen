"""An agent that gives up on an action, because the user said stop, must really stop it."""

import contextlib
import json

import anyio
from mcp import McpError
from mcp.types import CancelledNotification, CancelledNotificationParams, ClientNotification

from test_server import run


def test_cancelled_typing_stops(x11, tmp_path):
    timing = tmp_path / "timing"

    async def check(session):
        async def type_a_lot():
            with contextlib.suppress(McpError):  # "Request cancelled"
                await session.call_tool("type_text", {"text": "a" * 1500})  # takes over 10 s

        async with anyio.create_task_group() as group:
            group.start_soon(type_a_lot)
            await anyio.sleep(1.5)
            await session.send_notification(
                ClientNotification(
                    CancelledNotification(
                        method="notifications/cancelled",
                        params=CancelledNotificationParams(requestId=session._request_id - 1),
                    )
                )
            )
            with anyio.fail_after(4):
                while not (timing.exists() and '"action"' in timing.read_text()):
                    await anyio.sleep(0.05)
            group.cancel_scope.cancel()
        after = await session.call_tool("move_pointer", {"x": 10, "y": 10})
        assert not after.isError  # nothing is left locked

    run(x11.get_display_name(), check, LIVE_SCREEN_CONTROL="1", LIVE_SCREEN_TIMING=str(timing))
    first = next(s for s in map(json.loads, timing.read_text().splitlines()) if s["name"] == "action")
    assert first["ms"] < 3000
