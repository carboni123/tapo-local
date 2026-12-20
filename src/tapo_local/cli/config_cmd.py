"""``tapo config``: inspect and edit the plug-alias config file."""

from __future__ import annotations

from typing import Annotated

import typer
from rich.table import Table

from tapo_local.cli._common import ExitCode, emit, fail, out, state
from tapo_local.config import ConfigError, PlugTarget
from tapo_local.transport.http import DEFAULT_PORT, DEFAULT_TIMEOUT

app = typer.Typer(no_args_is_help=True, help="Manage plug aliases in the config file.")


@app.command()
def show(ctx: typer.Context) -> None:
    """Show the configured plugs."""
    st = state(ctx)
    try:
        cfg = st.config
    except ConfigError as e:
        fail(str(e), ExitCode.USAGE)

    def human() -> Table | str:
        if not cfg.plugs:
            return f"no plugs configured in {cfg.path}"
        t = Table("alias", "host", "port", "timeout", "", title=str(cfg.path))
        for alias, p in sorted(cfg.plugs.items()):
            t.add_row(
                alias,
                p.host,
                str(p.port),
                f"{p.timeout:g}s",
                "default" if alias == cfg.default else "",
            )
        return t

    emit(st, cfg.as_dict(), human)


@app.command()
def path(ctx: typer.Context) -> None:
    """Print the config file location."""
    out.print(str(state(ctx).config.path), highlight=False)


@app.command("add-plug")
def add_plug(
    ctx: typer.Context,
    alias: Annotated[str, typer.Argument(help="Short name, e.g. office.")],
    host: Annotated[str, typer.Argument(help="Plug IP or hostname.")],
    port: Annotated[int, typer.Option(min=1, max=65535)] = DEFAULT_PORT,
    timeout: Annotated[float, typer.Option(min=0.5)] = DEFAULT_TIMEOUT,
    default: Annotated[bool, typer.Option("--default", help="Make this the default plug.")] = False,
) -> None:
    """Add (or replace) a plug alias. The first alias added becomes the default."""
    st = state(ctx)
    try:
        cfg = st.config
        cfg.add_plug(PlugTarget(host, port, timeout, alias), make_default=default)
        cfg.save()
    except ConfigError as e:
        fail(str(e), ExitCode.USAGE)
    emit(st, cfg.as_dict(), lambda: f"saved {alias} -> {host} in {cfg.path}")


@app.command("remove-plug")
def remove_plug(
    ctx: typer.Context, alias: Annotated[str, typer.Argument(help="Alias to remove.")]
) -> None:
    """Remove a plug alias."""
    st = state(ctx)
    cfg = st.config
    if cfg.plugs.pop(alias, None) is None:
        fail(f"no plug alias {alias!r}", ExitCode.USAGE)
    if cfg.default == alias:
        cfg.default = next(iter(sorted(cfg.plugs)), None)
    cfg.save()
    emit(st, cfg.as_dict(), lambda: f"removed {alias}")
