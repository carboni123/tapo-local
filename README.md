# tapo-local — cloud-free control for Tapo P110 plugs

A TP-Link Tapo P110 is sold as "see your energy use in the app." Talk to it directly and it is
a **mains-rated, certified relay + power meter with Wi-Fi and Bluetooth that you can fully
script — with no app, no cloud and no TP-Link account.** This project does exactly that.

It speaks the plug's own **TPAP** protocol (SPAKE2+ handshake, AES-128-CCM session),
reverse-engineered from the Tapo Android app. The setup passcode is derived from the plug's MAC
address, so there is **zero cloud dependency**. By contrast, `python-kasa`, `plugp100` and
`tapo-py` all need your TP-Link cloud login, and they are currently broken by the TPAP
firmware (≥1.4.0) that this plug runs.

| Marketed as | Actually is |
|---|---|
| An app-controlled socket | A scriptable relay you drive from code |
| "Energy monitoring" chart | A live power meter (W) + history API you can pipe into Grafana |
| A timer plug | An on-device watchdog / kill-switch with hardware overload protection |
| Cloud/app required | Fully local; MAC-derived key, no account, works with the internet down |

## Install

Python 3.11+. Install the `tapo` command with [uv](https://docs.astral.sh/uv/) (or pipx):

```bash
uv tool install 'tapo-local[cli,ble,exporter] @ git+https://github.com/james-geiger/tapo-local'
```

The extras are:

- `cli`: the `tapo` command (typer, rich)
- `ble`: Bluetooth, needed only for the one-time `tapo setup` (bleak)
- `exporter`: `tapo exporter` (prometheus-client)

The library on its own needs only aiohttp and cryptography.

Enable shell completion with `tapo --install-completion`.

## Setup (one time, over Bluetooth)

The plug is **Bluetooth-only for setup**; it has no setup Wi-Fi AP. Put it in setup mode, then:

```bash
tapo setup
```

The wizard does the whole job in one connection:

1. It finds plugs in setup mode and lets you pick one, if there are several.
2. The plug scans for Wi-Fi (2.4 GHz only) and you pick a network.
3. It prompts for the password, hidden.
4. It joins the network and watches the connection status.

Press Ctrl-C at any point to abort. To run it unattended, pre-answer every prompt:

```bash
TAPO_WIFI_PASSWORD=… tapo setup --address AA:BB:CC:DD:EE:FF --ssid "MyWiFi" --yes
```

After it joins, the plug stops advertising over BLE and is controlled over Wi-Fi from then on.
Give it a DHCP reservation so its IP stays stable.

## Choosing a plug

Every command needs a plug. Point at one with `--host/-H` (or `TAPO_HOST`), or save named
aliases:

```bash
tapo config add-plug office 192.168.0.100     # first alias becomes the default
tapo config add-plug modem  192.168.0.101
tapo status                                   # uses the default (office)
tapo -p modem off
```

Aliases live in `~/.config/tapo-local/config.toml` (`tapo config path`). Precedence is: flag,
then environment variable (`TAPO_HOST`, `TAPO_PLUG`, `TAPO_PORT`, `TAPO_TIMEOUT`,
`TAPO_CONFIG`), then alias, then default.

## Commands

| Command | What it does |
|---|---|
| `tapo status` / `info` | relay, power, Wi-Fi, protection / full device info |
| `tapo on` / `off` / `toggle` / `reboot` / `rename NAME` | relay and device control |
| `tapo energy now` / `today` / `history` | live W, daily/monthly totals, hourly/daily buckets |
| `tapo energy dashboard` | live terminal dashboard with a 24 h sparkline |
| `tapo energy log --out power.csv` | append samples to a CSV |
| `tapo led show` / `on` / `off` / `night --start 22:00 --end 07:00` | status LED |
| `tapo timer auto-off --minutes 30` / `countdown --in 10m --to off` | on-device timers |
| `tapo protection show` / `set-overload --watts 300` | hardware protection, over-power cutoff |
| `tapo monitor grid` | **grid outage → run your failover hook** before the UPS dies |
| `tapo monitor server --target 192.168.0.50` | power-cycle a hung machine |
| `tapo monitor internet` | power-cycle a flaky modem when the internet is down |
| `tapo monitor appliance --notify CMD` | detect when a washer/dryer/printer **finishes** |
| `tapo exporter serve` | Prometheus `/metrics` (labelled by plug) |
| `tapo call METHOD [JSON]` | raw firmware command (advanced) |

All commands accept `--help`. A few behaviours are common to every command:

- **Output:** `-o json` gives machine-readable output on stdout. Logs and diagnostics go to
  stderr (`-v` for debug, `-q` for quiet).
- **Durations** can be written as `90`, `90s`, `10m` or `1h30m`.
- **Confirmation:** destructive commands (`reboot`, `monitor server`, `monitor internet`, `setup`)
  ask first. Pass `--yes` when stdin is not a terminal.
- **Exit codes:** `0` ok, `1` device error, `2` usage/config error, `3` plug unreachable,
  `130` interrupted.

## Library

```python
import asyncio
from tapo_local import TapoPlug


async def main():
    async with TapoPlug("192.168.0.100") as plug:
        print(await plug.is_on(), await plug.power_w())
        await plug.turn_off()


asyncio.run(main())
```

To depend on it from another project (such as a Home Assistant integration), pin a release tag
and leave out the extras: `tapo-local @ git+https://github.com/james-geiger/tapo-local@v0.3.0`.

`TapoPlug` re-handshakes and retries on its own when the ~15-minute session expires, so
long-running scripts are fine. Everything it raises derives from `tapo_local.TapoError`. See
[`examples/`](examples/) for longer samples.

## Run it as a service + Grafana

`deploy/` has **systemd units** for the exporter and the grid-outage monitor, driven by one env
file, plus a **Grafana dashboard**. See [`deploy/README.md`](deploy/README.md).

### Outage-detection wiring (important)

For `tapo monitor grid`, the plug is the **grid sensor**: it must be on a **non-UPS (raw
mains) outlet**, and the **router/AP and the monitoring host must be on the UPS**. A grid
failure then makes the plug go silent while the host (on battery, still networked) sees it and
runs the failover hook with up to an hour of runway. If the router isn't on the UPS, the
network dies with the grid and no failover is possible.

## Notes & gotchas

- **2.4 GHz only.** WPA3-SAE-only networks can fail to associate on some units; use WPA2 or
  WPA2/WPA3 mixed mode if setup stalls at "connecting."
- **Batched requests** (`multipleRequest`) are rejected by this firmware, so send one method at
  a time (the library does).
- **Units:** `get_current_power` is in watts and `get_energy_usage` is in mWh. The library
  converts energy to Wh. Calibrate against a known load if you need precision.
- **Scheduling:** schedule/antitheft rules are readable (`tapo call get_schedule_rules`), but
  creating rules uses a fiddly format with no verified helper here. Use `timer` instead.
- **Security:** the local key is derived from the plug's MAC + a fixed app secret, so anyone on
  your LAN who knows the scheme can control the plug. Keep it on a trusted network segment.

## Development

```bash
uv sync --all-extras
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
uv run pre-commit install
```

The layout is `src/tapo_local/`:

- `protocol/`: crypto, handshake, codec
- `transport/`: HTTP and BLE
- `client.py`: `TapoPlug`
- `monitors/`: pure state machines plus async loops
- `cli/`: the Typer app

## Legal & reverse engineering

This is an independent interoperability project, in the same spirit as
[python-kasa](https://github.com/python-kasa/python-kasa). The protocol was worked out by
analysing the freely available Tapo Android app; **no TP-Link code, firmware, or app binary is
included or redistributed here.** "Tapo" and "TP-Link" are trademarks of their owners; this
project is not affiliated with or endorsed by TP-Link. Use it on hardware you own, at your own
risk. Controlling mains-connected equipment can damage devices or cause hazards if misused.

## License

MIT — see [LICENSE](LICENSE).
