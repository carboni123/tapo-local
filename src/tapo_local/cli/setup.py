"""``tapo setup``: provision a plug onto Wi-Fi over Bluetooth, in one guided flow.

    discover plugs -> pick one -> handshake -> plug scans Wi-Fi -> pick network
    -> password -> confirm -> join -> watch status

Every prompt can be pre-answered with a flag, so the same command runs unattended.
"""

from __future__ import annotations

import json
import os
from contextlib import AsyncExitStack
from typing import Annotated

import typer
from rich.table import Table

from tapo_local.cli._common import ExitCode, emit, err, fail, interactive, out, run_async, state
from tapo_local.errors import TapoError
from tapo_local.protocol.codec import check_response, decode_b64_fields
from tapo_local.provisioning import (
    JoinResult,
    Network,
    require_plug,
    scan_networks,
    select_network,
    select_plug,
    send_wifi_credentials,
    wait_for_join,
)
from tapo_local.transport.ble import (
    DEFAULT_NAME_PREFIX,
    BleConfig,
    BleSession,
    FoundPlug,
    discover_plugs,
)

app = typer.Typer(help="Provision a plug onto Wi-Fi over Bluetooth (needs the 'ble' extra).")

PASSWORD_ENV = "TAPO_WIFI_PASSWORD"  # noqa: S105 -- env var name, not a secret

NamePrefix = Annotated[
    str, typer.Option(help="BLE name prefix of plugs in setup mode.", envvar="TAPO_BLE_PREFIX")
]
ScanTimeout = Annotated[float, typer.Option(min=1, help="Seconds to scan for plugs.")]
Address = Annotated[
    str | None, typer.Option("--address", "-a", help="BLE address of the plug (skips choosing).")
]


def _need(flag: str) -> None:
    if not interactive():
        fail(f"stdin is not a terminal; pass {flag}", ExitCode.USAGE)


def _choose(prompt: str, count: int) -> int:
    while True:
        idx: int = typer.prompt(prompt, type=int, err=True)
        if 1 <= idx <= count:
            return idx - 1
        err.print(f"pick a number between 1 and {count}")


def _plug_table(found: list[FoundPlug]) -> Table:
    t = Table("#", "name", "address", "rssi", title="Plugs in setup mode")
    for i, p in enumerate(found, 1):
        t.add_row(str(i), p.name, p.address, f"{p.rssi} dBm" if p.rssi is not None else "?")
    return t


def _network_table(nets: list[Network]) -> Table:
    t = Table(
        "#", "ssid", "signal", "security", "channel", title="Networks the plug can see (2.4 GHz)"
    )
    for i, n in enumerate(nets, 1):
        t.add_row(
            str(i),
            n.ssid,
            f"{n.signal_level}/4" if n.signal_level is not None else "?",
            n.key_type,
            str(n.channel or "?"),
        )
    t.caption = "0 = enter a hidden network"
    return t


async def _pick_plug(cfg: BleConfig, address: str | None, yes: bool) -> FoundPlug:
    while True:
        with err.status(f"scanning for plugs ({cfg.scan_timeout:g}s)…"):
            found = await discover_plugs(cfg)
        if address is not None:
            plug = select_plug(found, address)
            if plug is not None:
                return plug
        if found:
            break
        err.print(
            "[yellow]no plugs found.[/] Make sure the plug is in setup mode (LED blinking "
            "orange/green; hold the button ~5 s to reset) and close to this machine."
        )
        _need("--address (no plugs found)")
        if not typer.confirm("Scan again?", default=True, err=True):
            raise typer.Exit(ExitCode.DEVICE_ERROR)
    err.print(_plug_table(found))
    if len(found) == 1:
        if not yes:
            _need("--address or --yes")
            if not typer.confirm(
                f"Set up {found[0].name} ({found[0].address})?", default=True, err=True
            ):
                raise typer.Exit(ExitCode.USAGE)
        return found[0]
    _need("--address (several plugs found)")
    return found[_choose("Which plug?", len(found))]


def _pick_network(nets: list[Network], ssid: str | None, key_type: str | None) -> Network:
    chosen = select_network(nets, ssid)
    if chosen is not None:
        return Network(
            chosen.ssid, key_type or chosen.key_type, chosen.signal_level, chosen.channel
        )
    if ssid is not None:  # hidden, or out of the plug's range right now
        if key_type is None:
            fail(
                f"{ssid!r} is not in the plug's scan; pass --key-type (e.g. wpa2_psk) to join "
                "a hidden network",
                ExitCode.USAGE,
            )
        return Network(ssid, key_type)
    _need("--ssid")
    err.print(_network_table(nets))
    while True:
        idx: int = typer.prompt("Which network?", type=int, err=True)
        if idx == 0:
            name: str = typer.prompt("Hidden SSID", err=True)
            kt: str = key_type or typer.prompt("Security (key_type)", default="wpa2_psk", err=True)
            return Network(name, kt)
        if 1 <= idx <= len(nets):
            return nets[idx - 1]
        err.print(f"pick a number between 0 and {len(nets)}")


def _password(net: Network) -> str:
    if net.is_open:
        return ""
    if pw := os.environ.get(PASSWORD_ENV):
        return pw
    _need(f"${PASSWORD_ENV}")
    pw = typer.prompt(f"Wi-Fi password for {net.ssid!r}", hide_input=True, err=True)
    return str(pw)


@app.callback(invoke_without_command=True)
@run_async
async def setup(
    ctx: typer.Context,
    address: Address = None,
    ssid: Annotated[str | None, typer.Option(help="Network to join (skips choosing).")] = None,
    key_type: Annotated[
        str | None, typer.Option(help="Security type, e.g. wpa2_psk. Default: from the scan.")
    ] = None,
    name_prefix: NamePrefix = DEFAULT_NAME_PREFIX,
    scan_timeout: ScanTimeout = 20.0,
    join_polls: Annotated[int, typer.Option(min=1, help="Status checks after joining.")] = 30,
    join_poll_interval: Annotated[
        float, typer.Option(min=0.5, help="Seconds between checks.")
    ] = 3.0,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask for confirmation.")] = False,
) -> None:
    """Guided setup: find the plug, pick a Wi-Fi network, enter its password, join.

    The Wi-Fi password is read from a hidden prompt or $TAPO_WIFI_PASSWORD, never argv.
    """
    if ctx.invoked_subcommand is not None:
        return
    cfg = BleConfig(name_prefix=name_prefix, scan_timeout=scan_timeout)
    plug = await _pick_plug(cfg, address, yes)
    sent = False
    try:
        async with AsyncExitStack() as stack:
            with err.status(f"connecting to {plug.name}…"):
                dev = await stack.enter_async_context(BleSession(plug, cfg))
            err.print("[green]secure session established[/]")
            with err.status("plug is scanning for Wi-Fi…"):
                nets = await scan_networks(dev, cfg)
            net = _pick_network(nets, ssid, key_type)
            password = _password(net)
            if not yes:
                _need("--yes")
                if not typer.confirm(f"Join {plug.name} to {net.ssid!r}?", default=True, err=True):
                    raise typer.Exit(ExitCode.USAGE)
            await send_wifi_credentials(dev, cfg, net.ssid, password, net.key_type)
            sent = True
            err.print("credentials accepted; waiting for the plug to connect…")
            with err.status("connecting…") as spin:
                result = await wait_for_join(
                    dev,
                    join_polls,
                    join_poll_interval,
                    on_status=lambda st: spin.update(f"status: {st or '…'}"),
                )
    except (KeyboardInterrupt, typer.Abort):
        if sent:
            err.print(
                "[yellow]aborted after the Wi-Fi credentials were sent;[/] the plug may "
                "still join. If not, reset it and run setup again."
            )
        raise
    except TapoError:
        if sent:
            err.print("[yellow]the error happened after the credentials were sent.[/]")
        raise
    data = {
        "plug": plug.address,
        "ssid": net.ssid,
        "status": result.status,
        "connected": result.connected,
        "ip": result.ip,
        "mac": result.mac,
    }
    emit(state(ctx), data, lambda: _join_summary(net.ssid, result))
    if result.failed:
        raise typer.Exit(ExitCode.DEVICE_ERROR)


def _join_summary(ssid: str, r: JoinResult) -> str:
    mac = f" (MAC {r.mac})" if r.mac else ""
    if r.failed:
        return (
            f"[red]the plug could not join {ssid!r}[/] (status: {r.status}). Check the password "
            "and that the network is 2.4 GHz WPA2, then reset the plug and run setup again."
        )
    if r.ip:
        return (
            f"[green]connected to {ssid!r}[/]  IP: [bold]{r.ip}[/]{mac}\n"
            "Reserve this address in your router's DHCP settings, then save it:\n"
            f"  tapo config add-plug NAME {r.ip}"
        )
    if r.left_ble:
        return (
            f"the plug left Bluetooth, which usually means it joined {ssid!r}, but it did not "
            f"report an IP first. Find it in your router's client list{mac} and give it a DHCP "
            "reservation."
        )
    return (
        f"still waiting after the last check (status: {r.status}). The plug may finish joining "
        f"on its own; look for it in your router's client list{mac}. Use --join-polls to wait "
        "longer next time."
    )


@app.command("list")
@run_async
async def list_plugs(
    ctx: typer.Context,
    name_prefix: NamePrefix = DEFAULT_NAME_PREFIX,
    scan_timeout: ScanTimeout = 20.0,
) -> None:
    """List nearby plugs in setup mode."""
    with err.status("scanning…"):
        found = await discover_plugs(BleConfig(name_prefix=name_prefix, scan_timeout=scan_timeout))
    emit(
        state(ctx),
        [{"name": p.name, "address": p.address, "rssi": p.rssi} for p in found],
        lambda: _plug_table(found) if found else "no plugs found",
    )


async def _with_plug(
    address: str, name_prefix: str, scan_timeout: float
) -> tuple[BleConfig, FoundPlug]:
    cfg = BleConfig(name_prefix=name_prefix, scan_timeout=scan_timeout)
    with err.status("scanning…"):
        plug = require_plug(await discover_plugs(cfg), address)
    return cfg, plug


@app.command("info")
@run_async
async def ble_info(
    ctx: typer.Context,
    address: Annotated[str, typer.Option("--address", "-a", help="BLE address of the plug.")],
    name_prefix: NamePrefix = DEFAULT_NAME_PREFIX,
    scan_timeout: ScanTimeout = 20.0,
) -> None:
    """get_device_info over Bluetooth (advanced)."""
    cfg, plug = await _with_plug(address, name_prefix, scan_timeout)
    async with BleSession(plug, cfg) as dev:
        info = check_response(await dev.call("get_device_info"), "get_device_info")
    emit(state(ctx), decode_b64_fields(info))


@app.command("call")
@run_async
async def ble_call(
    ctx: typer.Context,
    method: Annotated[str, typer.Argument(help="Firmware method.")],
    address: Annotated[str, typer.Option("--address", "-a", help="BLE address of the plug.")],
    params: Annotated[str | None, typer.Argument(help="JSON object of parameters.")] = None,
    name_prefix: NamePrefix = DEFAULT_NAME_PREFIX,
    scan_timeout: ScanTimeout = 20.0,
) -> None:
    """Send a raw command over Bluetooth (advanced)."""
    try:
        parsed = json.loads(params) if params is not None else None
    except json.JSONDecodeError as e:
        fail(f"PARAMS is not valid JSON: {e}", ExitCode.USAGE)
    cfg, plug = await _with_plug(address, name_prefix, scan_timeout)
    async with BleSession(plug, cfg) as dev:
        resp = await dev.call(method, parsed)
    out.print_json(json.dumps(decode_b64_fields(resp)))
