"""Optional timing log for benchmarks. Off unless LIVE_SCREEN_TIMING names a file.

Only span names and durations are written: never pictures, text or window names.
"""

import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def span(name: str) -> Iterator[None]:
    path = os.environ.get("LIVE_SCREEN_TIMING")
    if not path:
        yield
        return
    began = time.perf_counter()
    try:
        yield
    finally:
        line = json.dumps({"name": name, "ms": (time.perf_counter() - began) * 1000})
        with open(path, "a") as out:
            out.write(line + "\n")
