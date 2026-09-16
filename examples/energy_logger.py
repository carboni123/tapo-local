"""Append power/energy samples to a CSV for later analysis or Grafana (CSV data source).

    python examples/energy_logger.py 192.168.0.100 --out power.csv --interval 10

Columns: iso_time,epoch,power_w,today_wh,month_wh,relay_on
Survives session expiry and Wi-Fi blips (the library re-handshakes automatically).
"""
import argparse
import asyncio
import csv
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tapo_local import TapoPlug


async def main(args):
    new = not os.path.exists(args.out)
    with open(args.out, "a", newline="", buffering=1) as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["iso_time", "epoch", "power_w", "today_wh", "month_wh", "relay_on"])
        async with TapoPlug(args.ip) as p:
            while True:
                try:
                    power = await p.power_w()
                    e = await p.energy()
                    on = int((await p.running_info())["device_on"])
                    row = [datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                           int(time.time()), power, e["today_energy_mwh"] / 1000, e["month_energy_mwh"] / 1000, on]
                    w.writerow(row)
                    print(*row, sep="\t")
                except Exception as ex:  # never let one bad sample kill a long log
                    print("skip:", ex, file=sys.stderr)
                await asyncio.sleep(args.interval)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ip")
    ap.add_argument("--out", default="power.csv")
    ap.add_argument("--interval", type=float, default=10.0)
    try:
        asyncio.run(main(ap.parse_args()))
    except KeyboardInterrupt:
        print("\nstopped")
