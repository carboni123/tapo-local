# Tapo P110 — cloud-free local toolkit

A TP-Link Tapo P110 is marketed as "see your energy use in the app." What it actually is,
once you talk to it directly, is a **~R$50 mains-rated, certified relay + power meter with
Wi-Fi and Bluetooth that you can fully script — with no app, no cloud, and no TP-Link
account.** This repo does exactly that.

Everything here speaks the plug's own **TPAP** protocol (SPAKE2+ handshake, AES-128-CCM
session), reverse-engineered from the Tapo Android app. The setup password is derived from
the plug's MAC address, so there is **zero cloud dependency** — unlike `python-kasa`,
`plugp100`, and `tapo-py`, which (a) all require your TP-Link cloud login and (b) are
currently broken by the TPAP firmware (≥1.4.0) this plug runs.

## Why it's underrated

| Marketed as | Actually is |
|---|---|
| An app-controlled socket | A scriptable relay you drive from code |
| "Energy monitoring" chart | A live power meter (W) + history API you can pipe into Grafana |
| A timer plug | An on-device watchdog / kill-switch with hardware overload protection |
| Cloud/app required | Fully local; MAC-derived key, no account, works with the internet down |

Compared to a bare ESP32 at the same price: you **can't** run your own firmware on it (it's a
Realtek RTL8720CF, not an ESP32, and the P110 has no published flash path). But you get a
sealed, UL/mains-safe switch + metering that you now control completely from Python — no
soldering, no relay wiring, no fire risk.

## Install

Python 3.10+ and three packages:

```bash
pip install -r requirements.txt      # bleak (BLE), cryptography, aiohttp
```

`bleak` is only needed for the one-time Bluetooth setup; day-to-day Wi-Fi control needs
just `cryptography` + `aiohttp`.

## Setup (one time)

The plug is **Bluetooth-only for setup** (no setup Wi-Fi AP). Provision it onto Wi-Fi over BLE:

```bash
python tapo_tpap.py scan               # see nearby networks the plug can join (2.4 GHz only)
python tapo_tpap.py join "YourSSID"    # prompts for the Wi-Fi password
```

After it joins, it stops advertising BLE and is controlled over Wi-Fi from then on. Give it a
DHCP reservation so its IP is stable.

## Core files

| File | What it is |
|---|---|
| `tapo_tpap.py` | BLE client — provisioning / re-provisioning (setup channel) |
| `tapo_ip.py` | Wi-Fi (HTTP/TPAP) client — CLI: `info`, `on`, `off`, `call <method> [json]` |
| `tapo_local.py` | **The library** — `TapoPlug`, an auto-reconnecting async API used by all examples |
| `power_monitor.py` | Grid-outage detector → cloud-failover trigger (uses the plug as a mains sensor) |

Quick check that Wi-Fi control works:

```bash
python tapo_ip.py 192.168.0.100 call get_current_power
python -c "import asyncio,tapo_local as t; print(asyncio.run(t.quick('192.168.0.100','get_device_info')))"
```

## Examples (`examples/`)

Run any of them with the plug's IP:

| Script | Use case |
|---|---|
| `control.py` | on / off / toggle / status / reboot |
| `energy_dashboard.py` | live terminal dashboard: power now, today/month, 24 h sparkline |
| `energy_logger.py` | append power/energy to a CSV (Grafana CSV source, spreadsheets) |
| `prometheus_exporter.py` | `/metrics` endpoint for Prometheus + Grafana |
| `server_watchdog.py` | ping a machine; if it hangs, **power-cycle it** through the plug |
| `internet_watchdog.py` | auto-reboot a flaky modem when the internet is down |
| `appliance_notifier.py` | detect washer/dryer/printer **finished** from its power drop → notify |
| `led_control.py` | status LED on/off + night-mode window |
| `timers.py` | on-device **auto-off** safety timer + one-shot **countdown** |
| `protection.py` | read overheat/overcurrent/overload status; set an over-power cutoff |
| (root) `power_monitor.py` | **grid outage → spin up cloud servers** before the UPS dies |

Example — a server hard-reset watchdog:

```bash
python examples/server_watchdog.py 192.168.0.100 --target 192.168.0.50 --port 22 \
    --fail-threshold 6 --off-seconds 15
```

Example — energy into Grafana:

```bash
python examples/prometheus_exporter.py 192.168.0.100     # then scrape host:9110/metrics
```

## Run it as a service + Grafana

`deploy/` has **systemd units** for the Prometheus exporter and the outage monitor, plus a
ready-made **Grafana dashboard** (`deploy/grafana/tapo-dashboard.json`) for power, energy,
relay state, Wi-Fi and protection status. See [`deploy/README.md`](deploy/README.md).

## Outage-detection wiring (important)

For `power_monitor.py` to work, the plug is the **grid sensor** and must be on a **non-UPS
(raw mains) outlet**; the **router/AP and the monitoring server must be on the UPS**. Then a
grid failure makes the plug go silent while the server (on battery, still networked) sees it
and triggers failover with ~1 h of runway. If the router isn't on the UPS, the network dies
with the grid and no failover is possible.

## Notes & gotchas

- **Session expiry:** the plug's login lasts ~15 min. `tapo_local.TapoPlug` re-handshakes and
  retries automatically, so long-running scripts are fine.
- **2.4 GHz only.** WPA3-SAE-only networks can fail to associate on some units; use WPA2 or
  WPA2/WPA3 mixed mode if setup stalls at "connecting."
- **Batched requests** (`multipleRequest`) are rejected by this firmware — send one method at a time (the library does).
- **Units:** `get_current_power.current_power` is watts; `get_energy_usage` reports `*_mwh`
  (milliwatt-hours). Calibrate against a known load if you need precision.
- **Scheduling:** `schedule`/`antitheft` rules are readable, but rule *creation* uses a fiddly
  format this toolkit doesn't ship a verified helper for — use `countdown` + `auto-off` for
  timing, or capture an app request if you need calendar schedules.
- **Security:** the local key is derived from the plug's MAC + a fixed app secret, so anyone
  on your LAN who knows the scheme can control the plug. It's a convenience-grade device;
  keep it on a trusted network segment.

## Legal & reverse engineering

This is an independent interoperability project, in the same spirit as
[python-kasa](https://github.com/python-kasa/python-kasa). The protocol was worked out by
analysing the freely available Tapo Android app; **no TP-Link code, firmware, or app binary is
included or redistributed here.** "Tapo" and "TP-Link" are trademarks of their owners; this
project is not affiliated with or endorsed by TP-Link. Use it on hardware you own, at your own
risk — controlling mains-connected equipment can damage devices or cause hazards if misused.

## License

MIT — see [LICENSE](LICENSE).
