"""Expose the plug's metrics for Prometheus/Grafana at http://<host>:9110/metrics.

    python examples/prometheus_exporter.py 192.168.0.100 --port 9110

Then scrape it:
    - job_name: tapo
      static_configs: [{targets: ['<this-host>:9110']}]

Metrics: tapo_power_watts, tapo_energy_today_wh, tapo_energy_month_wh, tapo_relay_on,
tapo_wifi_rssi_dbm, tapo_overheated, tapo_up. Pure stdlib HTTP server; one plug per port.
"""
import argparse
import asyncio
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tapo_local import TapoPlug

_latest = {"tapo_up": 0}
_lock = threading.Lock()


async def poller(ip: str, interval: float):
    async with TapoPlug(ip) as p:
        while True:
            m = {"tapo_up": 0}
            try:
                r = await p.running_info()
                e = await p.energy()
                m = {
                    "tapo_up": 1,
                    "tapo_power_watts": await p.power_w(),
                    "tapo_energy_today_wh": e["today_energy_mwh"] / 1000,
                    "tapo_energy_month_wh": e["month_energy_mwh"] / 1000,
                    "tapo_relay_on": int(r["device_on"]),
                    "tapo_wifi_rssi_dbm": r["rssi"],
                    "tapo_overheated": int(r["overheat_status"] != "normal"),
                }
            except Exception as ex:
                print("poll error:", ex, file=sys.stderr)
            with _lock:
                _latest.clear(); _latest.update(m)
            await asyncio.sleep(interval)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/metrics":
            self.send_response(404); self.end_headers(); return
        with _lock:
            body = "".join(f"{k} {v}\n" for k, v in _latest.items()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main(args):
    srv = HTTPServer(("0.0.0.0", args.port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"serving metrics on http://0.0.0.0:{args.port}/metrics  (plug {args.ip})")
    try:
        asyncio.run(poller(args.ip, args.interval))
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ip")
    ap.add_argument("--port", type=int, default=9110)
    ap.add_argument("--interval", type=float, default=5.0)
    main(ap.parse_args())
