"""``tapo monitor``: long-running watchdogs (run them under systemd)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from tapo_local.cli import _logging
from tapo_local.cli._common import ExitCode, confirm, fail, parse_duration, run_async, state
from tapo_local.hooks import DEFAULT_HOOK_TIMEOUT_S
from tapo_local.monitors import appliance, grid, internet, server
from tapo_local.probes import DEFAULT_INTERNET_PROBES, Endpoint

app = typer.Typer(no_args_is_help=True, help="Long-running monitors and watchdogs.")

Duration = Annotated[float, typer.Option(parser=parse_duration)]
LogFile = Annotated[
    Path | None, typer.Option(help="Also append log lines to this file.", dir_okay=False)
]
HookTimeout = Annotated[
    float, typer.Option(parser=parse_duration, help="Kill a hook after this long.")
]
Probes = Annotated[
    list[str] | None,
    typer.Option(
        "--probe",
        metavar="HOST:PORT",
        help="Internet check endpoint (repeatable). Default: 1.1.1.1:443, 8.8.8.8:53, 9.9.9.9:443.",
    ),
]


def _setup_logging(ctx: typer.Context, log_file: Path | None) -> None:
    st = state(ctx)
    _logging.configure(st.verbose, st.quiet, log_file)


def _probes(values: list[str] | None) -> tuple[Endpoint, ...]:
    if not values:
        return DEFAULT_INTERNET_PROBES
    try:
        return tuple(Endpoint.parse(v) for v in values)
    except ValueError as e:
        fail(str(e), ExitCode.USAGE)


@app.command("grid")
@run_async
async def grid_cmd(
    ctx: typer.Context,
    on_outage: Annotated[
        str | None,
        typer.Option(envvar="ON_OUTAGE", help="Shell command run when a grid outage is confirmed."),
    ] = None,
    on_restore: Annotated[
        str | None,
        typer.Option(envvar="ON_RESTORE", help="Shell command run when power/network comes back."),
    ] = None,
    on_network_loss: Annotated[
        str | None,
        typer.Option(
            envvar="ON_NETWORK_LOSS", help="Shell command run when plug AND internet are gone."
        ),
    ] = None,
    interval: Annotated[
        float,
        typer.Option(parser=parse_duration, envvar="PROBE_INTERVAL", help="Time between probes."),
    ] = 5.0,
    probe_timeout: Annotated[
        float,
        typer.Option(parser=parse_duration, envvar="PROBE_TIMEOUT", help="Per-probe timeout."),
    ] = 2.0,
    fail_threshold: Annotated[
        int,
        typer.Option(
            min=1, envvar="FAIL_THRESHOLD", help="Consecutive misses before declaring an outage."
        ),
    ] = 3,
    probe: Probes = None,
    hook_timeout: HookTimeout = DEFAULT_HOOK_TIMEOUT_S,
    log_file: LogFile = None,
) -> None:
    """Grid-outage detector: the plug (on raw mains) going silent while the internet is still
    up means the grid failed and this host is on UPS -- run the failover hook.

    Uses only TCP/ICMP liveness of the plug; no plug login is needed.
    """
    _setup_logging(ctx, log_file)
    t = state(ctx).target()
    await grid.run(
        grid.GridConfig(
            plug_host=t.host,
            plug_port=t.port,
            interval=interval,
            timeout=probe_timeout,
            fail_threshold=fail_threshold,
            on_outage=on_outage or None,
            on_restore=on_restore or None,
            on_network_loss=on_network_loss or None,
            hook_timeout=hook_timeout,
            internet_probes=_probes(probe),
        )
    )


@app.command("server")
@run_async
async def server_cmd(
    ctx: typer.Context,
    target: Annotated[str, typer.Option(help="Host to watch (powered through the plug).")],
    target_port: Annotated[
        int, typer.Option(min=0, max=65535, help="TCP port to probe; 0 = ICMP ping only.")
    ] = 22,
    interval: Duration = 10.0,
    probe_timeout: Duration = 3.0,
    fail_threshold: Annotated[int, typer.Option(min=1, help="Misses before power-cycling.")] = 6,
    off_seconds: Annotated[
        float, typer.Option(parser=parse_duration, help="How long power stays off.")
    ] = 15.0,
    boot_seconds: Annotated[
        float, typer.Option(parser=parse_duration, help="Grace period after power returns.")
    ] = 120.0,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask for confirmation.")] = False,
    log_file: LogFile = None,
) -> None:
    """Hardware watchdog: power-cycle a hung machine through the plug.

    Never run this on the machine being power-cycled.
    """
    st = state(ctx)
    confirm(
        f"This will hard power-cycle {target} via plug {st.target().label} when it hangs. "
        "Continue?",
        yes,
    )
    _setup_logging(ctx, log_file)
    plug = st.plug_client()
    try:
        await server.run(
            plug,
            server.ServerConfig(
                target=target,
                target_port=target_port or None,
                interval=interval,
                timeout=probe_timeout,
                fail_threshold=fail_threshold,
                off_seconds=off_seconds,
                boot_seconds=boot_seconds,
            ),
        )
    finally:
        await plug.close()


@app.command("internet")
@run_async
async def internet_cmd(
    ctx: typer.Context,
    down_minutes: Annotated[
        float, typer.Option(min=0.1, help="Minutes down before a reboot.")
    ] = 3.0,
    off_seconds: Annotated[
        float, typer.Option(parser=parse_duration, help="How long the modem stays off.")
    ] = 20.0,
    min_backoff: Annotated[
        float, typer.Option(parser=parse_duration, help="Wait after the first reboot.")
    ] = 300.0,
    max_backoff: Annotated[
        float, typer.Option(parser=parse_duration, help="Longest wait between reboots.")
    ] = 1800.0,
    interval: Duration = 15.0,
    probe_timeout: Duration = 3.0,
    probe: Probes = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask for confirmation.")] = False,
    log_file: LogFile = None,
) -> None:
    """Power-cycle the modem/router plugged into the plug when the internet stays down."""
    st = state(ctx)
    if min_backoff > max_backoff:
        fail("--min-backoff must not exceed --max-backoff", ExitCode.USAGE)
    confirm(
        f"This will power-cycle whatever is on plug {st.target().label} when the internet "
        "is down. Continue?",
        yes,
    )
    _setup_logging(ctx, log_file)
    plug = st.plug_client()
    try:
        await internet.run(
            plug,
            internet.InternetConfig(
                interval=interval,
                timeout=probe_timeout,
                down_minutes=down_minutes,
                off_seconds=off_seconds,
                min_backoff=min_backoff,
                max_backoff=max_backoff,
                probes=_probes(probe),
            ),
        )
    finally:
        await plug.close()


@app.command("appliance")
@run_async
async def appliance_cmd(
    ctx: typer.Context,
    notify: Annotated[
        str | None,
        typer.Option(
            help='Shell command run when the appliance finishes, e.g. "curl -d done ntfy.sh/topic".'
        ),
    ] = None,
    on_watts: Annotated[float, typer.Option(min=0, help="Above this draw it is running.")] = 20.0,
    idle_watts: Annotated[float, typer.Option(min=0, help="Below this draw it is idle.")] = 5.0,
    idle_minutes: Annotated[float, typer.Option(min=0, help="Idle this long = finished.")] = 3.0,
    interval: Duration = 10.0,
    hook_timeout: HookTimeout = DEFAULT_HOOK_TIMEOUT_S,
    log_file: LogFile = None,
) -> None:
    """Detect when an appliance (washer, dryer, printer) finishes from its power draw."""
    if idle_watts > on_watts:
        fail("--idle-watts must not exceed --on-watts", ExitCode.USAGE)
    _setup_logging(ctx, log_file)
    plug = state(ctx).plug_client()
    try:
        await appliance.run(
            plug,
            appliance.ApplianceConfig(
                on_watts=on_watts,
                idle_watts=idle_watts,
                idle_minutes=idle_minutes,
                interval=interval,
                notify=notify,
                hook_timeout=hook_timeout,
            ),
        )
    finally:
        await plug.close()
