"""The ``tapo`` command-line interface."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from tapo_local import __version__
from tapo_local.cli import (
    _logging,
    config_cmd,
    energy,
    exporter,
    led,
    monitor,
    protection,
    relay,
    setup,
    timer,
)
from tapo_local.cli._common import OutputFormat, State

app = typer.Typer(
    name="tapo",
    help="Cloud-free local control for TP-Link Tapo TPAP smart plugs (P110, P115, ...).",
    no_args_is_help=True,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
    pretty_exceptions_enable=False,
)


def _version(value: bool) -> None:
    if value:
        typer.echo(f"tapo-local {__version__}")
        raise typer.Exit()


@app.callback()
def root(
    ctx: typer.Context,
    plug: Annotated[
        str | None,
        typer.Option("--plug", "-p", envvar="TAPO_PLUG", help="Plug alias from the config file."),
    ] = None,
    host: Annotated[
        str | None,
        typer.Option(
            "--host", "-H", envvar="TAPO_HOST", help="Plug IP/hostname (overrides --plug)."
        ),
    ] = None,
    port: Annotated[
        int | None,
        typer.Option(
            envvar="TAPO_PORT",
            min=1,
            max=65535,
            help="Plug HTTP port \\[default: 80].",
            show_default=False,
        ),
    ] = None,
    timeout: Annotated[
        float | None,
        typer.Option(
            envvar="TAPO_TIMEOUT",
            min=0.5,
            help="Request timeout in seconds \\[default: 15].",
            show_default=False,
        ),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            envvar="TAPO_CONFIG",
            dir_okay=False,
            help="Config file \\[default: ~/.config/tapo-local/config.toml].",
            show_default=False,
        ),
    ] = None,
    output: Annotated[
        OutputFormat, typer.Option("--output", "-o", envvar="TAPO_OUTPUT", help="Output format.")
    ] = OutputFormat.table,
    verbose: Annotated[
        int,
        typer.Option(
            "--verbose",
            "-v",
            count=True,
            help="-v: debug logs, -vv: also tracebacks and library chatter.",
        ),
    ] = 0,
    quiet: Annotated[bool, typer.Option("--quiet", "-q", help="Only warnings and errors.")] = False,
    version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_version, is_eager=True, help="Show the version and exit."
        ),
    ] = False,
) -> None:
    ctx.obj = State(
        config_path=config,
        plug=plug,
        host=host,
        port=port,
        timeout=timeout,
        output=output,
        verbose=verbose,
        quiet=quiet,
    )
    _logging.configure(verbose, quiet)


relay.register(app)
app.add_typer(energy.app, name="energy")
app.add_typer(led.app, name="led")
app.add_typer(timer.app, name="timer")
app.add_typer(protection.app, name="protection")
app.add_typer(setup.app, name="setup")
app.add_typer(monitor.app, name="monitor")
app.add_typer(exporter.app, name="exporter")
app.add_typer(config_cmd.app, name="config")


def main() -> None:
    app()
