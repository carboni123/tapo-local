"""``tapo energy``: live power, totals, history, a terminal dashboard and a CSV logger."""

from __future__ import annotations

import asyncio
import csv
import logging
import sys
import time
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Annotated, TextIO

import typer
from rich.live import Live
from rich.panel import Panel
from rich.table import Table

from tapo_local.cli._common import (
    ExitCode,
    emit,
    err,
    fail,
    out,
    parse_duration,
    run_async,
    state,
)
from tapo_local.errors import TapoError
from tapo_local.models import EnergyInterval

log = logging.getLogger(__name__)
app = typer.Typer(no_args_is_help=True, help="Energy monitoring.")

BARS = " ▁▂▃▄▅▆▇█"
CSV_COLUMNS = ["iso_time", "epoch", "power_w", "today_wh", "month_wh", "relay_on"]


class Interval(StrEnum):
    hourly = "hourly"
    daily = "daily"

    @property
    def energy_interval(self) -> EnergyInterval:
        return EnergyInterval.HOURLY if self is Interval.hourly else EnergyInterval.DAILY


def sparkline(values: list[float]) -> str:
    if not values:
        return ""
    hi = max(values) or 1
    top = len(BARS) - 1
    return "".join(BARS[min(top, round(v / hi * top))] for v in values)


@app.command()
@run_async
async def now(ctx: typer.Context) -> None:
    """Instantaneous power draw (W)."""
    st = state(ctx)
    async with st.plug_client() as p:
        watts = await p.power_w()
    emit(st, {"power_w": watts}, lambda: f"{watts:.1f} W")


@app.command()
@run_async
async def today(ctx: typer.Context) -> None:
    """Energy and runtime totals for today and this month."""
    st = state(ctx)
    async with st.plug_client() as p:
        e = await p.energy()

    def human() -> Table:
        t = Table.grid(padding=(0, 2))
        t.add_row("today", f"{e.today_wh:.3f} Wh", f"{e.today_runtime_min} min on")
        t.add_row("this month", f"{e.month_wh:.3f} Wh", f"{e.month_runtime_min} min on")
        if e.charge:
            t.add_row("cost today", f"{e.charge[0]}", "(device tariff units)")
        return t

    emit(st, e, human)


@app.command()
@run_async
async def history(
    ctx: typer.Context,
    interval: Annotated[Interval, typer.Option(help="Bucket size.")] = Interval.hourly,
    since: Annotated[
        datetime | None,
        typer.Option(help="Start (local time). Default: 24 h (hourly) or 30 days (daily) ago."),
    ] = None,
    until: Annotated[datetime | None, typer.Option(help="End (local time). Default: now.")] = None,
) -> None:
    """Historical energy use in Wh per bucket."""
    st = state(ctx)
    end = until or datetime.now()
    start = since or end - (
        timedelta(days=1) if interval is Interval.hourly else timedelta(days=30)
    )
    if start >= end:
        fail("--since must be before --until", ExitCode.USAGE)
    async with st.plug_client() as p:
        h = await p.energy_history(
            interval.energy_interval, int(start.timestamp()), int(end.timestamp())
        )
    data: list[float] = list(h.get("data") or [])

    def human() -> str:
        if not data:
            return "no data"
        return (
            f"{start:%Y-%m-%d %H:%M} → {end:%Y-%m-%d %H:%M}  ({interval.value})\n"
            f"[{sparkline(data)}]  total {sum(data)} Wh, max {max(data)} Wh"
        )

    emit(
        st,
        {
            "interval": interval.value,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "data_wh": data,
        },
        human,
    )


@app.command()
@run_async
async def dashboard(
    ctx: typer.Context,
    refresh: Annotated[
        float, typer.Option(parser=parse_duration, help="Refresh period, e.g. 3s.")
    ] = 3.0,
) -> None:
    """Live terminal dashboard: power now, today/month totals, 24 h sparkline. Ctrl-C quits."""
    st = state(ctx)
    plug = st.plug_client()
    try:
        name = (await plug.info()).get("nickname") or st.target().label
        with Live(Panel("connecting…"), console=out, auto_refresh=False) as live:
            while True:
                try:
                    watts = await plug.power_w()
                    e = await plug.energy()
                    hist = list((await plug.energy_history()).get("data") or [])
                    relay_on = await plug.is_on()
                except TapoError as ex:
                    live.update(Panel(f"[red]read error:[/] {ex}", title=name), refresh=True)
                else:
                    t = Table.grid(padding=(0, 2))
                    t.add_row("relay", "[green]ON[/]" if relay_on else "[red]OFF[/]")
                    t.add_row("now", f"{watts:8.1f} W")
                    t.add_row("today", f"{e.today_wh:8.3f} Wh  ({e.today_runtime_min} min on)")
                    t.add_row("this month", f"{e.month_wh:8.3f} Wh")
                    if hist:
                        t.add_row("last 24 h", f"[{sparkline(hist)}]  max {max(hist)} Wh/h")
                    live.update(
                        Panel(
                            t, title=f"{name}  {datetime.now():%H:%M:%S}", subtitle="Ctrl-C to quit"
                        ),
                        refresh=True,
                    )
                await asyncio.sleep(refresh)
    finally:
        await plug.close()


@app.command("log")
@run_async
async def log_csv(
    ctx: typer.Context,
    out_path: Annotated[
        Path, typer.Option("--out", "-o", help="CSV file to append to ('-' for stdout).")
    ] = Path("power.csv"),
    interval: Annotated[
        float, typer.Option(parser=parse_duration, help="Sampling period, e.g. 10s.")
    ] = 10.0,
) -> None:
    """Append power/energy samples to a CSV (columns: iso_time, epoch, power_w, today_wh,
    month_wh, relay_on). Survives session expiry and Wi-Fi blips."""
    st = state(ctx)
    to_stdout = str(out_path) == "-"
    fh: TextIO
    if to_stdout:
        fh, new = sys.stdout, True
    else:
        new = not out_path.exists() or out_path.stat().st_size == 0
        fh = out_path.open("a", newline="", buffering=1, encoding="utf-8")
    plug = st.plug_client()
    try:
        w = csv.writer(fh)
        if new:
            w.writerow(CSV_COLUMNS)
        if not to_stdout:
            err.print(f"logging to {out_path} every {interval:g}s (Ctrl-C to stop)")
        while True:
            cycle = time.monotonic()
            try:
                watts = await plug.power_w()
                e = await plug.energy()
                relay_on = await plug.is_on()
            except TapoError as ex:  # one bad sample must not kill a long log
                log.warning("skipped sample: %s", ex)
            else:
                stamp = datetime.now().astimezone()
                w.writerow(
                    [
                        stamp.isoformat(timespec="seconds"),
                        int(stamp.timestamp()),
                        watts,
                        e.today_wh,
                        e.month_wh,
                        int(relay_on),
                    ]
                )
                fh.flush()
            await asyncio.sleep(max(0.0, interval - (time.monotonic() - cycle)))
    finally:
        await plug.close()
        if not to_stdout:
            fh.close()
