"""Custom automation: switch a load off if it draws more than a limit for too long.

Shows the pattern for long-running scripts: create the plug once, let it reconnect on its own
(the session expires every ~15 min), and treat TapoError as a skipped sample.

    uv run python examples/kettle_guard.py 192.168.0.100 1500 120
"""

import asyncio
import sys
import time

from tapo_local import TapoError, TapoPlug


async def main(host: str, limit_w: float, max_seconds: float) -> None:
    plug = TapoPlug(host)
    over_since: float | None = None
    try:
        while True:
            try:
                watts = await plug.power_w()
            except TapoError as e:
                print("read failed:", e)
            else:
                if watts <= limit_w:
                    over_since = None
                elif over_since is None:
                    over_since = time.monotonic()
                elif time.monotonic() - over_since > max_seconds:
                    print(f"{watts:.0f} W for over {max_seconds:.0f}s: switching off")
                    await plug.turn_off()
                    over_since = None
            await asyncio.sleep(5)
    finally:
        await plug.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], float(sys.argv[2]), float(sys.argv[3])))
