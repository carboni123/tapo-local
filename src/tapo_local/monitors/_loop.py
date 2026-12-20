from __future__ import annotations

import asyncio
import time


async def sleep_until_next(cycle_start: float, interval: float) -> None:
    """Keep a steady cadence regardless of how long the cycle's probes took."""
    remaining = interval - (time.monotonic() - cycle_start)
    if remaining > 0:
        await asyncio.sleep(remaining)
