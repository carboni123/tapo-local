"""Hardware watchdog: power-cycle a hung machine through the plug when it stops responding.

SAFETY: never run this on the machine being power-cycled.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from dataclasses import dataclass
from enum import StrEnum

from tapo_local.client import TapoPlug
from tapo_local.errors import TapoError
from tapo_local.monitors._loop import sleep_until_next
from tapo_local.probes import host_alive

log = logging.getLogger(__name__)


class ServerEvent(StrEnum):
    MISS = "miss"
    BACK_UP = "back_up"
    POWER_CYCLE = "power_cycle"


@dataclass
class ServerWatchdog:
    fail_threshold: int
    boot_cycles: int  # probe cycles to skip after a power cycle
    misses: int = 0
    cooling: int = 0

    def should_probe(self) -> bool:
        if self.cooling > 0:
            self.cooling -= 1
            return False
        return True

    def observe(self, alive: bool) -> ServerEvent | None:
        if alive:
            had_misses, self.misses = self.misses, 0
            return ServerEvent.BACK_UP if had_misses else None
        self.misses += 1
        if self.misses >= self.fail_threshold:
            self.misses = 0
            self.cooling = self.boot_cycles
            return ServerEvent.POWER_CYCLE
        return ServerEvent.MISS


@dataclass(frozen=True)
class ServerConfig:
    target: str
    target_port: int | None = 22  # None/0 = ICMP only
    interval: float = 10.0
    timeout: float = 3.0
    fail_threshold: int = 6
    off_seconds: float = 15.0
    boot_seconds: float = 120.0


async def power_cycle(plug: TapoPlug, off_seconds: float) -> None:
    await plug.turn_off()
    await asyncio.sleep(off_seconds)
    await plug.turn_on()


async def run(plug: TapoPlug, cfg: ServerConfig) -> None:
    log.info(
        "watchdog on %s via plug %s; reset after %d misses (~%.0fs)",
        cfg.target,
        plug.host,
        cfg.fail_threshold,
        cfg.fail_threshold * cfg.interval,
    )
    wd = ServerWatchdog(cfg.fail_threshold, math.ceil(cfg.boot_seconds / cfg.interval))
    while True:
        cycle = time.monotonic()
        if wd.should_probe():
            match wd.observe(await host_alive(cfg.target, cfg.target_port, cfg.timeout)):
                case ServerEvent.MISS:
                    log.warning("%s miss %d/%d", cfg.target, wd.misses, cfg.fail_threshold)
                case ServerEvent.BACK_UP:
                    log.info("%s back up", cfg.target)
                case ServerEvent.POWER_CYCLE:
                    log.critical("POWER-CYCLING %s (off %ss)", cfg.target, cfg.off_seconds)
                    try:
                        await power_cycle(plug, cfg.off_seconds)
                        log.info("powered back on; waiting %ss for boot", cfg.boot_seconds)
                    except TapoError as e:
                        log.error("power cycle failed: %s", e)
                case None:
                    pass
        await sleep_until_next(cycle, cfg.interval)
