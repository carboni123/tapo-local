"""``tapo exporter``: Prometheus metrics endpoint."""

from __future__ import annotations

from typing import Annotated

import typer

from tapo_local.cli._common import ExitCode, fail, parse_duration, run_async, state
from tapo_local.exporter import DEFAULT_LISTEN_HOST, DEFAULT_LISTEN_PORT, Listen, serve

app = typer.Typer(no_args_is_help=True, help="Prometheus exporter (needs the 'exporter' extra).")


@app.command("serve")
@run_async
async def serve_cmd(
    ctx: typer.Context,
    listen: Annotated[
        str,
        typer.Option(
            envvar="TAPO_EXPORTER_LISTEN",
            help="[HOST:]PORT to serve /metrics on. Use 0.0.0.0:PORT to expose it.",
        ),
    ] = f"{DEFAULT_LISTEN_HOST}:{DEFAULT_LISTEN_PORT}",
    interval: Annotated[
        float, typer.Option(parser=parse_duration, envvar="TAPO_POLL_INTERVAL", help="Poll period.")
    ] = 5.0,
    aliases: Annotated[
        list[str] | None,
        typer.Option(
            "--plug",
            "-p",
            help="Config alias to export (repeatable). Default: the globally selected plug.",
        ),
    ] = None,
) -> None:
    """Serve tapo_* gauges (labelled by plug) for Prometheus to scrape."""
    st = state(ctx)
    try:
        where = Listen.parse(listen)
    except ValueError as e:
        fail(str(e), ExitCode.USAGE)
    targets = [st.target(a) for a in aliases] if aliases else [st.target()]
    await serve(targets, where, interval)
