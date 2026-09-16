"""Notify when an appliance finishes, by watching its power draw.

Plug a washer/dryer/dishwasher/3D-printer/kettle into the Tapo plug. This watches the power:
once it has been RUNNING (above --on-watts) and then drops BELOW --idle-watts for
--idle-minutes straight, it fires --notify (any shell command: ntfy, curl, mail, ...).

    python examples/appliance_notifier.py 192.168.0.100 \
        --on-watts 20 --idle-watts 5 --idle-minutes 3 \
        --notify "curl -d 'laundry done' ntfy.sh/my-topic"

State machine: WAITING -> (draw>on) RUNNING -> (draw<idle for idle-minutes) DONE -> WAITING.
"""
import argparse
import asyncio
import os
import subprocess
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tapo_local import TapoPlug


def log(msg):
    print(f"{datetime.now():%H:%M:%S}  {msg}", flush=True)


async def main(args):
    async with TapoPlug(args.ip) as plug:
        log(f"Watching {args.ip}: run>{args.on_watts}W, done when <{args.idle_watts}W for {args.idle_minutes} min.")
        state = "WAITING"
        idle_since = None
        while True:
            try:
                w = await plug.power_w()
            except Exception as e:
                log(f"read error: {e}"); await asyncio.sleep(args.interval); continue

            if state == "WAITING":
                if w > args.on_watts:
                    state, idle_since = "RUNNING", None
                    log(f"started ({w:.0f} W)")
            elif state == "RUNNING":
                if w < args.idle_watts:
                    idle_since = idle_since or time.monotonic()
                    if (time.monotonic() - idle_since) >= args.idle_minutes * 60:
                        log(f"DONE (idle {args.idle_minutes} min at {w:.0f} W)")
                        if args.notify:
                            subprocess.run(args.notify, shell=True)
                        state, idle_since = "WAITING", None
                else:
                    idle_since = None  # power came back -> still running
            await asyncio.sleep(args.interval)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ip")
    ap.add_argument("--on-watts", type=float, default=20.0)
    ap.add_argument("--idle-watts", type=float, default=5.0)
    ap.add_argument("--idle-minutes", type=float, default=3.0)
    ap.add_argument("--interval", type=float, default=10.0)
    ap.add_argument("--notify", help="shell command to run when the appliance finishes")
    try:
        asyncio.run(main(ap.parse_args()))
    except KeyboardInterrupt:
        print("\nstopped")
