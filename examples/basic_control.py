"""Minimal library usage: read status and power, then toggle the relay.

uv run python examples/basic_control.py 192.168.0.100
"""

import asyncio
import sys

from tapo_local import TapoPlug


async def main(host: str) -> None:
    async with TapoPlug(host) as plug:
        info = await plug.info()
        print(f"{info.get('nickname') or info.get('model')}: {await plug.power_w():.1f} W")
        print("relay is now", "ON" if await plug.toggle() else "OFF")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
