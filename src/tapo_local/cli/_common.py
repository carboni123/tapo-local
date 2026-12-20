"""Shared CLI plumbing: global state, async bridge, output and error -> exit-code mapping."""

from __future__ import annotations

import asyncio
import dataclasses
import functools
import json
import re
import sys
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from enum import Enum, StrEnum
from pathlib import Path
from typing import Any, NoReturn, ParamSpec, TypeVar

import typer
from rich.console import Console, RenderableType
from rich.markup import escape

from tapo_local.client import TapoPlug
from tapo_local.config import Config, ConfigError, PlugTarget
from tapo_local.errors import MissingExtraError, TapoError, TransportError

P = ParamSpec("P")
R = TypeVar("R")

out = Console()  # data -> stdout
err = Console(stderr=True)  # diagnostics -> stderr


class ExitCode:
    OK = 0
    DEVICE_ERROR = 1
    USAGE = 2
    UNREACHABLE = 3
    INTERRUPTED = 130


class OutputFormat(StrEnum):
    table = "table"
    json = "json"


@dataclass
class State:
    config_path: Path | None = None
    plug: str | None = None
    host: str | None = None
    port: int | None = None
    timeout: float | None = None
    output: OutputFormat = OutputFormat.table
    verbose: int = 0
    quiet: bool = False
    _config: Config | None = None

    @property
    def config(self) -> Config:
        if self._config is None:
            self._config = Config.load(self.config_path)
        return self._config

    def target(self, alias: str | None = None) -> PlugTarget:
        return self.config.resolve(
            alias=alias or self.plug,
            host=None if alias else self.host,
            port=self.port,
            timeout=self.timeout,
        )

    def plug_client(self) -> TapoPlug:
        t = self.target()
        return TapoPlug(t.host, port=t.port, timeout=t.timeout)

    @property
    def json(self) -> bool:
        return self.output is OutputFormat.json


def state(ctx: typer.Context) -> State:
    obj = ctx.find_root().obj
    if not isinstance(obj, State):  # pragma: no cover - the root callback always sets it
        obj = ctx.find_root().obj = State()
    return obj


def fail(message: str, code: int = ExitCode.DEVICE_ERROR) -> NoReturn:
    err.print(f"[bold red]error:[/] {escape(message)}", highlight=False)
    raise typer.Exit(code)


def _handle(exc: BaseException, verbose: int) -> NoReturn:
    if verbose >= 2:
        err.print_exception()
    match exc:
        case KeyboardInterrupt() | typer.Abort():
            err.print("\naborted", style="yellow")
            raise typer.Exit(ExitCode.INTERRUPTED)
        case ConfigError() | MissingExtraError():
            fail(str(exc), ExitCode.USAGE)
        case TransportError():
            fail(str(exc), ExitCode.UNREACHABLE)
        case TapoError():
            fail(str(exc), ExitCode.DEVICE_ERROR)
    raise exc


def run_async(fn: Callable[P, Coroutine[Any, Any, R]]) -> Callable[P, R]:
    """Let a Typer command be ``async def``; map library errors onto exit codes.

    Commands must take ``ctx: typer.Context`` (Typer passes parameters as keywords)."""

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        ctx = kwargs.get("ctx")
        verbose = state(ctx).verbose if isinstance(ctx, typer.Context) else 0
        try:
            return asyncio.run(fn(*args, **kwargs))
        except (KeyboardInterrupt, typer.Abort, TapoError) as e:
            _handle(e, verbose)

    return wrapper


def emit(st: State, data: Any, human: Callable[[], RenderableType | str] | None = None) -> None:
    """Print ``data`` as JSON (``--output json``) or a human rendering to stdout."""
    if st.json or human is None:
        out.print_json(json.dumps(data, default=_json_default))
    else:
        out.print(human())


def _json_default(o: Any) -> Any:
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return {k: v for k, v in dataclasses.asdict(o).items() if k != "raw"}
    if isinstance(o, Enum):
        return o.value
    if isinstance(o, Path):
        return str(o)
    raise TypeError(f"not JSON serializable: {type(o).__name__}")


def interactive() -> bool:
    return sys.stdin.isatty()


def confirm(message: str, yes: bool, flag: str = "--yes") -> None:
    """Ask before a destructive action; ``--yes`` skips it, and non-TTY stdin requires it."""
    if yes:
        return
    if not interactive():
        fail(f"{message} -- refusing without confirmation; pass {flag}", ExitCode.USAGE)
    if not typer.confirm(message, default=False, err=True):
        raise typer.Exit(ExitCode.USAGE)


# --- value parsers --------------------------------------------------------------------

_DURATION_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)?", re.IGNORECASE)
_UNIT_S = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001, None: 1.0}


def parse_duration(value: str | float) -> float:
    """Seconds from ``90``, ``90s``, ``10m``, ``1h30m`` or ``250ms``."""
    if isinstance(value, int | float):
        return float(value)
    text = value.strip().replace(" ", "")
    pos, total = 0, 0.0
    while pos < len(text):
        m = _DURATION_RE.match(text, pos)
        if not m or m.end() == pos:
            raise typer.BadParameter(f"invalid duration {value!r} (try 90s, 10m, 1h30m)")
        total += float(m.group(1)) * _UNIT_S[(m.group(2) or "").lower() or None]
        pos = m.end()
    if not text:
        raise typer.BadParameter("empty duration")
    return total


def parse_hhmm(value: str) -> int:
    """Minutes since midnight from ``HH:MM``."""
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", value.strip())
    if not m:
        raise typer.BadParameter(f"expected HH:MM (24h), got {value!r}")
    return int(m.group(1)) * 60 + int(m.group(2))


def fmt_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"
