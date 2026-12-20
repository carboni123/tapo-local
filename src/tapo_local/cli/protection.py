"""``tapo protection``: overheat / overcurrent / overload status and the over-power cutoff."""

from __future__ import annotations

from typing import Annotated

import typer
from rich.table import Table

from tapo_local.cli._common import ExitCode, emit, fail, run_async, state

app = typer.Typer(no_args_is_help=True, help="Hardware protection.")


@app.command()
@run_async
async def show(ctx: typer.Context) -> None:
    """Protection status and the configured over-power cutoff."""
    st = state(ctx)
    async with st.plug_client() as p:
        r = await p.running_info()
        over = await p.overload_protection()
        rated = await p.max_power()
    data = {
        "rated_max_w": rated,
        "overload_enabled": bool(over.get("enabled")),
        "overload_w": over.get("protection_power"),
        "overheat": r.overheat_status,
        "overcurrent": r.overcurrent_status,
        "over_power": r.power_protection_status,
        "charging": r.charging_status,
    }

    def human() -> Table:
        t = Table.grid(padding=(0, 2))
        t.add_row("rated max power", f"{rated} W")
        t.add_row(
            "overload cutoff", f"ON @ {data['overload_w']} W" if data["overload_enabled"] else "off"
        )
        for k in ("overheat", "overcurrent", "over_power", "charging"):
            t.add_row(k.replace("_", "-"), str(data[k]))
        return t

    emit(st, data, human)


@app.command("set-overload")
@run_async
async def set_overload(
    ctx: typer.Context,
    watts: Annotated[int | None, typer.Option(min=1, help="Cut the relay above this draw.")] = None,
    disable: Annotated[bool, typer.Option("--disable", help="Turn the cutoff off.")] = False,
) -> None:
    """Set (or disable) the on-device over-power cutoff."""
    if disable == (watts is not None):
        fail("pass exactly one of --watts N or --disable", ExitCode.USAGE)
    async with state(ctx).plug_client() as p:
        if watts is not None:
            rated = await p.max_power()
            if watts > rated:
                fail(f"--watts {watts} exceeds the plug's rated {rated} W", ExitCode.USAGE)
        await p.set_overload_protection(watts or 0, enabled=not disable)
    msg = "overload protection disabled" if disable else f"cut off above {watts} W"
    emit(state(ctx), {"enabled": not disable, "watts": watts}, lambda: msg)
