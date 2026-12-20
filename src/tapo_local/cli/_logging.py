"""Logging setup for the CLI: stdlib logging to stderr, Rich-formatted on a TTY."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from rich.console import Console
from rich.logging import RichHandler

_FMT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"


def level_for(verbosity: int, quiet: bool) -> int:
    if quiet:
        return logging.WARNING
    return logging.DEBUG if verbosity >= 1 else logging.INFO


def configure(verbosity: int = 0, quiet: bool = False, log_file: Path | None = None) -> None:
    """Route logs to stderr (and optionally a file). Safe to call more than once."""
    level = level_for(verbosity, quiet)
    handlers: list[logging.Handler] = []
    if sys.stderr.isatty():
        handlers.append(
            RichHandler(console=Console(stderr=True), show_path=False, log_time_format=_DATEFMT)
        )
    else:  # systemd / pipes: plain lines, journald adds its own timestamps but files don't
        h = logging.StreamHandler(sys.stderr)
        h.setFormatter(logging.Formatter(_FMT, _DATEFMT))
        handlers.append(h)
    if log_file is not None:
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setFormatter(logging.Formatter(_FMT, _DATEFMT))
        handlers.append(fh)
    logging.basicConfig(level=level, handlers=handlers, force=True)
    # Third-party chatter only at -vv.
    for noisy in ("aiohttp", "asyncio", "bleak"):
        logging.getLogger(noisy).setLevel(logging.DEBUG if verbosity >= 2 else logging.WARNING)
