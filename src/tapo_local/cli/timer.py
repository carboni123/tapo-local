"""``tapo timer``: on-device auto-off and one-shot countdown (they run on the plug itself)."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated

import typer

from tapo_local.cli._common import ExitCode, emit, fail, parse_duration, run_async, state

app = typer.Typer(no_args_is_help=True, help="On-device timers.")


class Target(StrEnum):
    on = "on"
    off = "off"


@app.command()
@run_async
async def show(ctx: typer.Context) -> None:
    """Current auto-off and countdown settings."""
    st = state(ctx)
    async with st.plug_client() as p:
        emit(st, {"auto_off": await p.auto_off(), "countdown": await p.countdown()})


@app.command("auto-off")
@run_async
async def auto_off(
    ctx: typer.Context,
    minutes: Annotated[
        int | None, typer.Option(min=1, help="Turn off N minutes after switching on.")
    ] = None,
    disable: Annotated[
        bool, typer.Option("--disable", help="Turn the auto-off timer off.")
    ] = False,
) -> None:
    """Safety cap: the plug switches itself off N minutes after being switched on."""
    if disable == (minutes is not None):
        fail("pass exactly one of --minutes N or --disable", ExitCode.USAGE)
    async with state(ctx).plug_client() as p:
        await p.set_auto_off(not disable, minutes)
    msg = "auto-off disabled" if disable else f"auto-off after {minutes} min"
    emit(state(ctx), {"enabled": not disable, "minutes": minutes}, lambda: msg)


@app.command()
@run_async
async def countdown(
    ctx: typer.Context,
    in_: Annotated[
        float | None,
        typer.Option("--in", parser=parse_duration, help="Delay, e.g. 90s, 10m, 1h."),
    ] = None,
    to: Annotated[Target, typer.Option(help="Relay state when the countdown ends.")] = Target.off,
    clear: Annotated[bool, typer.Option("--clear", help="Remove any pending countdown.")] = False,
) -> None:
    """One-shot: switch the relay on/off after a delay, counted down by the plug."""
    st = state(ctx)
    if clear and in_ is None:
        async with st.plug_client() as p:
            await p.clear_countdown()
        emit(st, {"cleared": True}, lambda: "countdown cleared")
        return
    if clear or in_ is None:
        fail("pass exactly one of --in DURATION or --clear", ExitCode.USAGE)
    delay = round(in_)
    async with st.plug_client() as p:
        await p.set_countdown(delay, turn_on=to is Target.on)
    emit(
        st, {"delay_s": delay, "to": to.value}, lambda: f"will turn {to.value.upper()} in {delay}s"
    )
