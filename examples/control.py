"""Relay control + status for a Tapo plug. The most basic building block.

    python examples/control.py 192.168.0.100 status
    python examples/control.py 192.168.0.100 on
    python examples/control.py 192.168.0.100 off
    python examples/control.py 192.168.0.100 toggle
    python examples/control.py 192.168.0.100 reboot
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tapo_local import TapoPlug


async def main(args):
    async with TapoPlug(args.ip) as p:
        if args.action == "status":
            r = await p.running_info()
            info = await p.info()
            print(f"model     : {info.get('model')}  ({info.get('nickname') or 'no nickname'})")
            print(f"relay     : {'ON' if r['device_on'] else 'OFF'}   on_time={r['on_time']}s")
            print(f"power     : {await p.power_w()} W")
            print(f"wifi      : {info.get('ssid')}  rssi={r['rssi']} dBm  (signal {r['signal_level']}/4)")
            print(f"protection: overheat={r['overheat_status']} overcurrent={r['overcurrent_status']} "
                  f"overload={r['power_protection_status']}")
        elif args.action == "on":
            await p.turn_on(); print("relay ON")
        elif args.action == "off":
            await p.turn_off(); print("relay OFF")
        elif args.action == "toggle":
            print("relay", "ON" if await p.toggle() else "OFF")
        elif args.action == "reboot":
            await p.reboot(); print("rebooting the plug's controller (the socket keeps its state)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ip")
    ap.add_argument("action", choices=["status", "on", "off", "toggle", "reboot"])
    asyncio.run(main(ap.parse_args()))
