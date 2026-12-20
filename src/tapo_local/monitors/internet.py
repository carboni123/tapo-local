"""Power-cycle a flaky modem/router through the plug when the internet stays down.

Cutting the modem also cuts this host's internet for the reboot, so the plug and this monitor
must stay powered. Exponential backoff stops endless cycling during an upstream ISP outage.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from tapo_local.client import TapoPlug
from tapo_local.errors import TapoError
from tapo_local.monitors._loop import sleep_until_next
from tapo_local.monitors.server import power_cycle
from tapo_local.probes import DEFAULT_INTERNET_PROBES, Endpoint, internet_alive

log = logging.getLogger(__name__)


class InternetEvent(StrEnum):
    DOWN = "down"
    RESTORED = "restored"
    REBOOT = "reboot"


@dataclass
class InternetWatchdog:
    down_after_s: float
    min_backoff_s: float
    max_backoff_s: float
    down_since: float | None = None
    backoff_s: float = 0.0

    def __post_init__(self) -> None:
        self.backoff_s = self.min_backoff_s

    def down_for(self, now: float) -> float:
        return 0.0 if self.down_since is None else now - self.down_since

    def observe(self, up: bool, now: float) -> InternetEvent | None:
        if up:
            was_down = self.down_since is not None
            self.down_since, self.backoff_s = None, self.min_backoff_s
            return InternetEvent.RESTORED if was_down else None
        if self.down_since is None:
            self.down_since = now
        if self.down_for(now) >= self.down_after_s:
            return InternetEvent.REBOOT
        return InternetEvent.DOWN

    def rebooted(self) -> float:
        """Call after a reboot; returns how long to wait before probing again."""
        wait = self.backoff_s
        self.down_since = None
        self.backoff_s = min(self.backoff_s * 2, self.max_backoff_s)
        return wait


@dataclass(frozen=True)
class InternetConfig:
    interval: float = 15.0
    timeout: float = 3.0
    down_minutes: float = 3.0
    off_seconds: float = 20.0
    min_backoff: float = 300.0
    max_backoff: float = 1800.0
    probes: Sequence[Endpoint] = field(default=DEFAULT_INTERNET_PROBES)


async def run(plug: TapoPlug, cfg: InternetConfig) -> None:
    log.info("internet watchdog via plug %s; reboot after %s min down", plug.host, cfg.down_minutes)
    wd = InternetWatchdog(cfg.down_minutes * 60, cfg.min_backoff, cfg.max_backoff)
    while True:
        cycle = time.monotonic()
        up = await internet_alive(cfg.timeout, cfg.probes)
        match wd.observe(up, time.monotonic()):
            case InternetEvent.RESTORED:
                log.info("internet restored")
            case InternetEvent.DOWN:
                log.warning("internet down for %.1f min", wd.down_for(time.monotonic()) / 60)
            case InternetEvent.REBOOT:
                log.critical(
                    "REBOOTING modem (off %ss, then wait %.0f min)",
                    cfg.off_seconds,
                    wd.backoff_s / 60,
                )
                try:
                    await power_cycle(plug, cfg.off_seconds)
                except TapoError as e:
                    log.error("power cycle failed: %s", e)
                await asyncio.sleep(wd.rebooted())
            case None:
                pass
        await sleep_until_next(cycle, cfg.interval)
