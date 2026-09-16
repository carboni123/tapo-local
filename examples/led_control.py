"""Control the plug's status LED, including a night-mode window (times in local minutes).

    python examples/led_control.py 192.168.0.100 show
    python examples/led_control.py 192.168.0.100 on
    python examples/led_control.py 192.168.0.100 off
    python examples/led_control.py 192.168.0.100 night --start 22:00 --end 07:00

'night' turns the LED off during the window and on outside it -- handy for a plug in a
bedroom. Minutes are minutes-since-midnight local time (22:00 -> 1320).
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tapo_local import TapoPlug


def hhmm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


async def main(args):
    async with TapoPlug(args.ip) as p:
        if args.action == "show":
            print(await p.led())
        elif args.action == "on":
            await p.set_led(on=True, rule="always"); print("LED always on")
        elif args.action == "off":
            await p.set_led(on=False, rule="never"); print("LED off")
        elif args.action == "night":
            await p.set_led(rule="night_mode", night_mode={
                "night_mode_type": "custom", "start_time": hhmm(args.start), "end_time": hhmm(args.end)})
            print(f"LED night mode {args.start}-{args.end}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ip")
    ap.add_argument("action", choices=["show", "on", "off", "night"])
    ap.add_argument("--start", default="22:00")
    ap.add_argument("--end", default="07:00")
    asyncio.run(main(ap.parse_args()))
