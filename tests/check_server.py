"""Start the real server and time it over MCP. Saves nothing, sends nothing out."""

import asyncio
import base64
import io
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client
from PIL import Image


async def main():
    import os

    env = get_default_environment()
    env |= {k: os.environ[k] for k in ("DISPLAY", "XAUTHORITY") if k in os.environ}
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from live_screen.server import main; main()"],
        env=env,
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        print("tools:", [t.name for t in (await session.list_tools()).tools])

        async def call(name, **args):
            start = time.perf_counter()
            result = await session.call_tool(name, args)
            ms = round((time.perf_counter() - start) * 1000)
            if result.isError:
                sys.exit(f"{name} failed: {result.content[0].text}")
            info = [c.text for c in result.content if c.type == "text"]
            for c in result.content:
                if c.type == "image":
                    raw = base64.b64decode(c.data)
                    image = Image.open(io.BytesIO(raw))
                    flat = image.convert("L").getextrema()
                    info.append(f"{image.size} {len(raw) // 1024} KB range={flat}")
            print(f"{name} {args}: {ms} ms", *info, sep=" | ")

        for _ in range(4):
            await call("see_screen")
        await call("see_screen", since=10**9, timeout=1)
        await call("zoom_screen", x=0, y=0, width=500, height=500)


asyncio.run(main())
