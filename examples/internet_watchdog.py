"""Auto-reboot the modem/router when the internet goes down.

Plug the modem (or router) into the Tapo plug. When external connectivity has been down for
a sustained window, power-cycle it. Useful for flaky ISP modems that need an occasional kick.

    python examples/internet_watchdog.py 192.168.0.100 --down-minutes 3 --off-seconds 20

NOTE: if you cut power to the modem, THIS machine also loses internet during the reboot.
The plug and this monitor must stay powered (e.g. on a UPS) for the cycle to complete.
Backoff prevents endless cycling if the ISP outage is upstream and not your modem's fault.
"""
import argparse
import asyncio
import os
import socket
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tapo_local import TapoPlug

PROBES = [("1.1.1.1", 443), ("8.8.8.8", 53), ("9.9.9.9", 443)]


def internet_up(timeout: float) -> bool:
    for host, port in PROBES:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def log(msg):
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}", flush=True)


async def main(args):
    async with TapoPlug(args.ip) as plug:
        log(f"Internet watchdog via plug {args.ip}. Reboot modem after {args.down_minutes} min down.")
        down_since = None
        backoff = args.min_backoff
        while True:
            if internet_up(args.timeout):
                if down_since is not None:
                    log("internet restored.")
                down_since, backoff = None, args.min_backoff
            else:
                down_since = down_since or time.monotonic()
                dmin = (time.monotonic() - down_since) / 60
                log(f"internet down for {dmin:.1f} min")
                if dmin >= args.down_minutes:
                    log(f"REBOOTING modem (off {args.off_seconds}s, then wait {backoff/60:.0f} min).")
                    await plug.turn_off()
                    await asyncio.sleep(args.off_seconds)
                    await plug.turn_on()
                    await asyncio.sleep(backoff)                       # give it time to come back
                    down_since = None
                    backoff = min(backoff * 2, args.max_backoff)       # exponential backoff
            await asyncio.sleep(args.interval)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ip")
    ap.add_argument("--interval", type=float, default=15.0)
    ap.add_argument("--timeout", type=float, default=3.0)
    ap.add_argument("--down-minutes", type=float, default=3.0)
    ap.add_argument("--off-seconds", type=float, default=20.0)
    ap.add_argument("--min-backoff", type=float, default=300.0, help="seconds to wait after a reboot")
    ap.add_argument("--max-backoff", type=float, default=1800.0)
    try:
        asyncio.run(main(ap.parse_args()))
    except KeyboardInterrupt:
        print("\nstopped")
