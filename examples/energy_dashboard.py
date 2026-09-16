"""Live energy dashboard in the terminal -- the P110's headline feature, cloud-free.

Refreshes in place with instantaneous power, today's totals, and a 24-hour sparkline.

    python examples/energy_dashboard.py 192.168.0.100
    python examples/energy_dashboard.py 192.168.0.100 --interval 2
"""
import argparse
import asyncio
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tapo_local import TapoPlug

try:  # Unicode blocks/box-drawing need UTF-8; legacy Windows consoles default to cp1252
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BARS = " ▁▂▃▄▅▆▇█"


def sparkline(values):
    hi = max(values) or 1
    return "".join(BARS[min(len(BARS) - 1, round(v / hi * (len(BARS) - 1)))] for v in values)


async def main(args):
    async with TapoPlug(args.ip) as p:
        info = await p.info()
        name = info.get("nickname") or info.get("model")
        while True:
            power = await p.power_w()
            e = await p.energy()
            hist = await p.energy_history(interval=60)  # hourly, last 24 h (Wh per bucket)
            on = (await p.running_info())["device_on"]
            charge = e.get("electricity_charge", [0, 0, 0])
            print("\x1b[2J\x1b[H", end="")  # clear + home
            print(f"  {name}   relay {'ON ' if on else 'OFF'}   {datetime.now():%H:%M:%S}")
            print(f"  ┌{'─' * 46}┐")
            print(f"  │  now        {power:8.1f} W{' ' * 26}│")
            print(f"  │  today      {e['today_energy_mwh'] / 1000:8.3f} Wh   ({e['today_runtime']} min on){' ' * 9}│")
            print(f"  │  this month {e['month_energy_mwh'] / 1000:8.3f} Wh{' ' * 24}│")
            print(f"  │  cost today {charge[0]:8}   (device tariff units){' ' * 6}│")
            print(f"  └{'─' * 46}┘")
            print(f"  last 24h  [{sparkline(hist['data'])}]  max {max(hist['data'])} Wh/h")
            print("\n  Ctrl-C to stop")
            await asyncio.sleep(args.interval)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ip")
    ap.add_argument("--interval", type=float, default=3.0)
    try:
        asyncio.run(main(ap.parse_args()))
    except KeyboardInterrupt:
        print("\nstopped")
