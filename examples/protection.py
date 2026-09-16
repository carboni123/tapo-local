"""Read protection status and set an overload (over-power) cutoff on the plug itself.

The P110 has hardware protection that trips the relay off on its own: overheat, overcurrent,
charging, and a configurable over-power threshold. This shows all four and lets you set the
over-power limit -- e.g. auto-cut a questionable load if it ever exceeds 300 W.

    python examples/protection.py 192.168.0.100 show
    python examples/protection.py 192.168.0.100 set-overload --watts 300
    python examples/protection.py 192.168.0.100 set-overload --disable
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
            status = await p.protection_status()
            over = await p.overload_protection()
            print(f"rated max power     : {await p.max_power()} W")
            print(f"overload protection : {'ON @ ' + str(over['protection_power']) + ' W' if over['enabled'] else 'off'}")
            print(f"overheat status     : {status['overheat_status']}")
            print(f"overcurrent status  : {status['overcurrent_status']}")
            print(f"over-power status   : {status['power_protection_status']}")
            print(f"charging status     : {status['charging_status']}")
        elif args.action == "set-overload":
            if args.disable:
                await p.set_overload_protection(0, enabled=False); print("overload protection disabled")
            else:
                await p.set_overload_protection(args.watts, enabled=True)
                print(f"overload protection set: cut off above {args.watts} W")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ip")
    ap.add_argument("action", choices=["show", "set-overload"])
    ap.add_argument("--watts", type=int, default=300)
    ap.add_argument("--disable", action="store_true")
    asyncio.run(main(ap.parse_args()))
