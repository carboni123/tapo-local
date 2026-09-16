"""On-device timers that keep running even if your server/PC is off.

auto-off : after the relay is switched ON, the plug turns itself OFF after N minutes.
           Great as a safety cap for irons, heaters, chargers, soldering irons.
countdown: a one-shot "turn on/off after N seconds" that the plug counts down itself.

    python examples/timers.py 192.168.0.100 show
    python examples/timers.py 192.168.0.100 auto-off --minutes 30
    python examples/timers.py 192.168.0.100 auto-off --disable
    python examples/timers.py 192.168.0.100 countdown --seconds 600 --off      # off in 10 min
    python examples/timers.py 192.168.0.100 countdown --seconds 60  --on       # on in 1 min
    python examples/timers.py 192.168.0.100 countdown --clear
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tapo_local import TapoPlug


async def main(args):
    async with TapoPlug(args.ip) as p:
        if args.action == "show":
            print("auto_off :", await p.auto_off())
            print("countdown:", await p.countdown())
        elif args.action == "auto-off":
            if args.disable:
                await p.set_auto_off(False); print("auto-off disabled")
            else:
                await p.set_auto_off(True, args.minutes); print(f"auto-off after {args.minutes} min")
        elif args.action == "countdown":
            if args.clear:
                await p.clear_countdown(); print("countdown cleared")
            else:
                await p.set_countdown(args.seconds, turn_on=args.on)
                print(f"will turn {'ON' if args.on else 'OFF'} in {args.seconds}s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ip")
    ap.add_argument("action", choices=["show", "auto-off", "countdown"])
    ap.add_argument("--minutes", type=int, default=30)
    ap.add_argument("--disable", action="store_true")
    ap.add_argument("--seconds", type=int, default=600)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--on", action="store_true", help="countdown turns the relay ON")
    g.add_argument("--off", action="store_true", help="countdown turns the relay OFF (default)")
    ap.add_argument("--clear", action="store_true")
    asyncio.run(main(ap.parse_args()))
