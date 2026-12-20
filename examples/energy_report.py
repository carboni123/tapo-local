"""Print the last 24 hours of energy use as a small text chart.

uv run python examples/energy_report.py 192.168.0.100
"""

import asyncio
import sys
from datetime import datetime, timedelta

from tapo_local import EnergyInterval, TapoPlug


async def main(host: str) -> None:
    end = datetime.now().replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=1)
    async with TapoPlug(host) as plug:
        hist = await plug.energy_history(
            EnergyInterval.HOURLY, int(start.timestamp()), int(end.timestamp())
        )
    data = hist.get("data") or []
    peak = max(data, default=0) or 1
    for i, wh in enumerate(data):
        hour = start + timedelta(hours=i)
        print(f"{hour:%a %H:00}  {wh:6} Wh  {'#' * round(wh / peak * 40)}")
    print(f"total: {sum(data)} Wh")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
