"""``tapo led``: the status LED, including a night-mode window."""

from __future__ import annotations

from typing import Annotated

import typer

from tapo_local.cli._common import emit, fmt_hhmm, parse_hhmm, run_async, state
from tapo_local.models import LedRule

app = typer.Typer(no_args_is_help=True, help="Status LED.")


@app.command()
@run_async
async def show(ctx: typer.Context) -> None:
    """Current LED settings."""
    st = state(ctx)
    async with st.plug_client() as p:
        emit(st, await p.led())


@app.command("on")
@run_async
async def led_on(ctx: typer.Context) -> None:
    """LED always on."""
    async with state(ctx).plug_client() as p:
        await p.set_led(on=True, rule=LedRule.ALWAYS)
    emit(state(ctx), {"led_rule": LedRule.ALWAYS}, lambda: "LED always on")


@app.command("off")
@run_async
async def led_off(ctx: typer.Context) -> None:
    """LED always off."""
    async with state(ctx).plug_client() as p:
        await p.set_led(on=False, rule=LedRule.NEVER)
    emit(state(ctx), {"led_rule": LedRule.NEVER}, lambda: "LED off")


@app.command()
@run_async
async def night(
    ctx: typer.Context,
    start: Annotated[
        str, typer.Option(metavar="HH:MM", help="LED goes dark at this local time.")
    ] = "22:00",
    end: Annotated[
        str, typer.Option(metavar="HH:MM", help="LED comes back at this local time.")
    ] = "07:00",
) -> None:
    """LED off during a nightly window, on outside it."""
    start_min, end_min = parse_hhmm(start), parse_hhmm(end)
    async with state(ctx).plug_client() as p:
        await p.set_led(rule=LedRule.NIGHT_MODE, night_start_min=start_min, night_end_min=end_min)
    emit(
        state(ctx),
        {"led_rule": LedRule.NIGHT_MODE, "start": start, "end": end},
        lambda: f"LED night mode {fmt_hhmm(start_min)}-{fmt_hhmm(end_min)}",
    )
