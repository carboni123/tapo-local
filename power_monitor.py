"""Grid-power outage detector using a Tapo smart plug as a mains liveness sensor.

The plug sits on a NON-UPS (raw mains) outlet. The server running this script sits on
the UPS, along with the router/AP. When the grid fails, the plug loses power and stops
answering the network within seconds, while the server (on battery) keeps running and
keeps its network path. That silence is the outage signal, and it fires your failover
hook with ~1 hour of UPS runway to spin up cloud servers.

Detection logic (edge-triggered, debounced, with an internet cross-check):

    plug unreachable for N consecutive probes
        AND the internet is still reachable from here   -> GRID OUTAGE  -> run --on-outage
        AND the internet is ALSO unreachable            -> NETWORK/total loss -> run --on-network-loss
    plug reachable again after an outage                -> POWER RESTORED -> run --on-restore

The internet cross-check is what stops a Wi-Fi/AP hiccup from being mistaken for a grid
outage: if the plug is unreachable because the whole network blipped, the internet probe
fails too, and we do NOT spin up cloud servers (we couldn't reach the cloud anyway).

Example:
    python power_monitor.py --plug 192.168.0.100 \
        --on-outage "python failover_up.py" \
        --on-restore "python failover_down.py"

Nothing here needs the plug's credentials or the cloud; it is pure TCP/ICMP liveness.
"""

from __future__ import annotations

import argparse
import shlex
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone

# Stable, anycast, always-on endpoints for the "is the internet still there?" check.
INTERNET_PROBES = [("1.1.1.1", 443), ("8.8.8.8", 53), ("9.9.9.9", 443)]


def now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


class Logger:
    def __init__(self, path: str | None):
        self.fh = open(path, "a", buffering=1, encoding="utf-8") if path else None

    def __call__(self, level: str, msg: str) -> None:
        line = f"{now()} [{level}] {msg}"
        print(line, flush=True)
        if self.fh:
            self.fh.write(line + "\n")


def tcp_alive(host: str, port: int, timeout: float) -> bool:
    """True if a TCP connection to host:port completes (or is actively refused = host up)."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (ConnectionRefusedError, ConnectionResetError):
        return True  # something answered -> the host is powered and on the network
    except OSError:
        return False


def icmp_alive(host: str, timeout: float) -> bool:
    """One system ping. Complements TCP; catches hosts that drop TCP but still ping."""
    flag = "-n" if sys.platform.startswith("win") else "-c"
    wait = ["-w", str(int(timeout * 1000))] if sys.platform.startswith("win") else ["-W", str(max(1, int(timeout)))]
    try:
        r = subprocess.run(["ping", flag, "1", *wait, host],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout + 2)
        return r.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def plug_alive(ip: str, port: int, timeout: float) -> bool:
    # TCP is the primary signal (fast, no privileges); fall back to ICMP so a closed
    # port or a brief TCP stall doesn't read as an outage on its own.
    return tcp_alive(ip, port, timeout) or icmp_alive(ip, timeout)


def internet_alive(timeout: float) -> bool:
    return any(tcp_alive(h, p, timeout) for h, p in INTERNET_PROBES)


def run_hook(cmd: str | None, log: Logger, label: str) -> None:
    if not cmd:
        return
    log("HOOK", f"{label}: running: {cmd}")
    try:
        # shell=True so users can pass full command lines / pipelines
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=600)
        out = (r.stdout or "").strip()
        err = (r.stderr or "").strip()
        if out:
            log("HOOK", f"{label} stdout: {out[:2000]}")
        if err:
            log("HOOK", f"{label} stderr: {err[:2000]}")
        log("HOOK", f"{label}: exit {r.returncode}")
    except subprocess.TimeoutExpired:
        log("HOOK", f"{label}: TIMED OUT after 600s")
    except Exception as e:  # a broken hook must never kill the monitor
        log("ERROR", f"{label}: hook failed: {e!r}")


def monitor(args) -> None:
    log = Logger(args.log)
    log("INFO", f"Watching plug {args.plug}:{args.port} every {args.interval}s; "
                f"declare outage after {args.fail_threshold} consecutive misses "
                f"(~{args.fail_threshold * args.interval}s).")

    # Startup sanity so the operator sees a clear baseline.
    if not plug_alive(args.plug, args.port, args.timeout):
        log("WARN", "Plug is NOT reachable at startup. Check the IP and that it is on mains power.")
    else:
        log("INFO", "Plug reachable at startup. Baseline OK.")
    if not internet_alive(args.timeout):
        log("WARN", "Internet is NOT reachable at startup. Failover would not be possible right now.")

    state = "UP"              # UP -> OUTAGE ; UP -> NETLOSS ; back to UP on recovery
    misses = 0
    while True:
        cycle = time.monotonic()
        up = plug_alive(args.plug, args.port, args.timeout)

        if up:
            if state != "UP":
                log("RESTORE", f"Plug reachable again after {state}. Power/network restored.")
                run_hook(args.on_restore, log, "on-restore")
            elif misses:
                log("INFO", f"Plug recovered after {misses} miss(es) (transient).")
            state, misses = "UP", 0
        else:
            misses += 1
            log("WARN", f"Plug miss {misses}/{args.fail_threshold}.")
            if misses >= args.fail_threshold and state == "UP":
                net = internet_alive(args.timeout)
                if net:
                    log("OUTAGE", "GRID OUTAGE confirmed: plug silent, internet still up. "
                                  "Server is on UPS battery - failing over.")
                    state = "OUTAGE"
                    run_hook(args.on_outage, log, "on-outage")
                else:
                    log("NETLOSS", "Plug silent AND internet down: network/total loss, not a clean "
                                   "grid-outage signal. Cloud failover not attempted.")
                    state = "NETLOSS"
                    run_hook(args.on_network_loss, log, "on-network-loss")

        # keep a steady cadence regardless of how long probes took
        sleep = args.interval - (time.monotonic() - cycle)
        if sleep > 0:
            time.sleep(sleep)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--plug", required=True, help="plug IP address (e.g. 192.168.0.100)")
    p.add_argument("--port", type=int, default=80, help="TCP port to probe (default: 80, the Tapo control port)")
    p.add_argument("--interval", type=float, default=5.0, help="seconds between probes (default: 5)")
    p.add_argument("--timeout", type=float, default=2.0, help="per-probe timeout seconds (default: 2)")
    p.add_argument("--fail-threshold", type=int, default=3,
                   help="consecutive missed probes before declaring an outage (default: 3)")
    p.add_argument("--on-outage", help="shell command to run when a grid outage is confirmed")
    p.add_argument("--on-restore", help="shell command to run when power/network is restored")
    p.add_argument("--on-network-loss", help="shell command to run when both plug and internet are unreachable")
    p.add_argument("--log", help="append timestamped events to this file as well as stdout")
    args = p.parse_args()
    try:
        monitor(args)
    except KeyboardInterrupt:
        print("\nstopped", flush=True)


if __name__ == "__main__":
    main()
