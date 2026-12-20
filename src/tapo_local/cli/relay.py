"""Root-level commands: relay control, device info and the raw ``call`` escape hatch."""

from __future__ import annotations

import json
from typing import Annotated, Any

import typer
from rich.table import Table

from tapo_local.cli._common import ExitCode, confirm, emit, fail, run_async, state
from tapo_local.protocol.codec import decode_b64_fields


def _onoff(on: bool) -> str:
    return "[green]ON[/]" if on else "[red]OFF[/]"


def register(app: typer.Typer) -> None:
    @app.command()
    @run_async
    async def status(ctx: typer.Context) -> None:
        """Relay state, power draw, Wi-Fi and protection status."""
        st = state(ctx)
        async with st.plug_client() as p:
            info = await p.info()
            r = await p.running_info()
            watts = await p.power_w()
        data = {
            "model": info.get("model"),
            "nickname": info.get("nickname"),
            "device_on": r.device_on,
            "on_time_s": r.on_time_s,
            "power_w": watts,
            "ssid": info.get("ssid"),
            "rssi_dbm": r.rssi_dbm,
            "signal_level": r.signal_level,
            "overheat": r.overheat_status,
            "overcurrent": r.overcurrent_status,
            "overload": r.power_protection_status,
        }

        def human() -> Table:
            t = Table.grid(padding=(0, 2))
            t.add_row("plug", f"{data['nickname'] or '-'}  ({data['model']})")
            t.add_row("relay", f"{_onoff(r.device_on)}  on for {r.on_time_s}s")
            t.add_row("power", f"{watts:.1f} W")
            t.add_row("wifi", f"{data['ssid']}  {r.rssi_dbm} dBm  (signal {r.signal_level}/4)")
            t.add_row(
                "protection",
                f"overheat={r.overheat_status} overcurrent={r.overcurrent_status} "
                f"overload={r.power_protection_status}",
            )
            return t

        emit(st, data, human)

    @app.command()
    @run_async
    async def info(ctx: typer.Context) -> None:
        """Full device info (get_device_info) as JSON."""
        st = state(ctx)
        async with st.plug_client() as p:
            emit(st, await p.info())

    @app.command()
    @run_async
    async def on(ctx: typer.Context) -> None:
        """Switch the relay on."""
        async with state(ctx).plug_client() as p:
            await p.turn_on()
        emit(state(ctx), {"device_on": True}, lambda: f"relay {_onoff(True)}")

    @app.command()
    @run_async
    async def off(ctx: typer.Context) -> None:
        """Switch the relay off."""
        async with state(ctx).plug_client() as p:
            await p.turn_off()
        emit(state(ctx), {"device_on": False}, lambda: f"relay {_onoff(False)}")

    @app.command()
    @run_async
    async def toggle(ctx: typer.Context) -> None:
        """Flip the relay and print the new state."""
        async with state(ctx).plug_client() as p:
            now_on = await p.toggle()
        emit(state(ctx), {"device_on": now_on}, lambda: f"relay {_onoff(now_on)}")

    @app.command()
    @run_async
    async def reboot(
        ctx: typer.Context,
        yes: Annotated[
            bool, typer.Option("--yes", "-y", help="Don't ask for confirmation.")
        ] = False,
    ) -> None:
        """Reboot the plug's controller (the relay keeps its state)."""
        st = state(ctx)
        confirm(f"Reboot plug {st.target().label}?", yes)
        async with st.plug_client() as p:
            await p.reboot()
        emit(st, {"rebooting": True}, lambda: "rebooting")

    @app.command()
    @run_async
    async def rename(
        ctx: typer.Context,
        name: Annotated[str, typer.Argument(help="New nickname shown in the Tapo app.")],
    ) -> None:
        """Set the plug's nickname."""
        async with state(ctx).plug_client() as p:
            await p.set_nickname(name)
        emit(state(ctx), {"nickname": name}, lambda: f"renamed to {name!r}")

    @app.command()
    @run_async
    async def call(
        ctx: typer.Context,
        method: Annotated[str, typer.Argument(help="Firmware method, e.g. get_device_usage.")],
        params: Annotated[
            str | None, typer.Argument(help="JSON object of parameters.", show_default=False)
        ] = None,
    ) -> None:
        """Send a raw command and print the full response (advanced)."""
        parsed: dict[str, Any] | None = None
        if params is not None:
            try:
                parsed = json.loads(params)
            except json.JSONDecodeError as e:
                fail(f"PARAMS is not valid JSON: {e}", ExitCode.USAGE)
            if not isinstance(parsed, dict):
                fail("PARAMS must be a JSON object", ExitCode.USAGE)
        async with state(ctx).plug_client() as p:
            resp = await p.call(method, parsed)
        emit(state(ctx), decode_b64_fields(resp))
