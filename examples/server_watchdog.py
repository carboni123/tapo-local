"""Hardware watchdog: power-cycle a hung machine through the plug when it stops responding.

Plug the target machine (or its PSU) into the Tapo plug. This monitor pings the machine;
after N consecutive misses it cuts power, waits, and powers back on -- a remote hard reset
for a box that has locked up and no longer responds to SSH/IPMI.

    python examples/server_watchdog.py 192.168.0.100 --target 192.168.0.50 \
        --fail-threshold 6 --interval 10 --off-seconds 15

SAFETY: never point --target at a service you can't afford to hard-cut, and do NOT run this
monitor on the same machine you are power-cycling.
"""
import argparse
import asyncio
import os
import socket
import subprocess
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tapo_local import TapoPlug


def alive(host: str, port: int, timeout: float) -> bool:
    if port:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except (ConnectionRefusedError, ConnectionResetError):
            return True
        except OSError:
            return False
    flag = "-n" if sys.platform.startswith("win") else "-c"
    try:
        return subprocess.run(["ping", flag, "1", host], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=timeout + 2).returncode == 0
    except Exception:
        return False


def log(msg):
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}", flush=True)


async def main(args):
    async with TapoPlug(args.ip) as plug:
        log(f"Watchdog on {args.target} via plug {args.ip}. "
            f"Reset after {args.fail_threshold} misses (~{args.fail_threshold * args.interval}s).")
        misses = 0
        cooling = 0  # cycles to skip after a reset so the box can boot
        while True:
            if cooling > 0:
                cooling -= 1
            elif alive(args.target, args.port, args.timeout):
                if misses:
                    log(f"{args.target} back up.")
                misses = 0
            else:
                misses += 1
                log(f"{args.target} miss {misses}/{args.fail_threshold}")
                if misses >= args.fail_threshold:
                    log("POWER-CYCLING the target.")
                    await plug.turn_off()
                    await asyncio.sleep(args.off_seconds)
                    await plug.turn_on()
                    log(f"powered back on; waiting {args.boot_seconds}s for boot.")
                    misses = 0
                    cooling = int(args.boot_seconds / args.interval)
            await asyncio.sleep(args.interval)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ip", help="plug IP")
    ap.add_argument("--target", required=True, help="host to watch")
    ap.add_argument("--port", type=int, default=22, help="TCP port to probe (0 = ICMP ping)")
    ap.add_argument("--interval", type=float, default=10.0)
    ap.add_argument("--timeout", type=float, default=3.0)
    ap.add_argument("--fail-threshold", type=int, default=6)
    ap.add_argument("--off-seconds", type=float, default=15.0)
    ap.add_argument("--boot-seconds", type=float, default=120.0)
    try:
        asyncio.run(main(ap.parse_args()))
    except KeyboardInterrupt:
        print("\nstopped")
