"""Notify when an appliance (washer, dryer, 3D printer, ...) finishes, from its power draw.

WAITING -(draw > on_watts)-> RUNNING -(draw < idle_watts for idle_minutes)-> DONE -> WAITING
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from enum import StrEnum

from tapo_local.client import TapoPlug
from tapo_local.errors import TapoError
from tapo_local.hooks import DEFAULT_HOOK_TIMEOUT_S, run_hook
from tapo_local.monitors._loop import sleep_until_next

log = logging.getLogger(__name__)


class ApplianceState(StrEnum):
    WAITING = "WAITING"
    RUNNING = "RUNNING"


class ApplianceEvent(StrEnum):
    STARTED = "started"
    DONE = "done"


@dataclass
class ApplianceMonitor:
    on_watts: float
    idle_watts: float
    idle_s: float
    state: ApplianceState = ApplianceState.WAITING
    idle_since: float | None = None

    def __post_init__(self) -> None:
        if self.idle_watts > self.on_watts:
            raise ValueError("idle_watts must not exceed on_watts")

    def observe(self, watts: float, now: float) -> ApplianceEvent | None:
        if self.state is ApplianceState.WAITING:
            if watts > self.on_watts:
                self.state, self.idle_since = ApplianceState.RUNNING, None
                return ApplianceEvent.STARTED
            return None
        if watts >= self.idle_watts:
            self.idle_since = None  # still running
            return None
        if self.idle_since is None:
            self.idle_since = now
        if now - self.idle_since >= self.idle_s:
            self.state, self.idle_since = ApplianceState.WAITING, None
            return ApplianceEvent.DONE
        return None


@dataclass(frozen=True)
class ApplianceConfig:
    on_watts: float = 20.0
    idle_watts: float = 5.0
    idle_minutes: float = 3.0
    interval: float = 10.0
    notify: str | None = None
    hook_timeout: float = DEFAULT_HOOK_TIMEOUT_S


async def run(plug: TapoPlug, cfg: ApplianceConfig) -> None:
    mon = ApplianceMonitor(cfg.on_watts, cfg.idle_watts, cfg.idle_minutes * 60)
    log.info(
        "watching %s: running above %sW, done below %sW for %s min",
        plug.host,
        cfg.on_watts,
        cfg.idle_watts,
        cfg.idle_minutes,
    )
    while True:
        cycle = time.monotonic()
        try:
            watts = await plug.power_w()
        except TapoError as e:
            log.warning("read error: %s", e)
        else:
            match mon.observe(watts, time.monotonic()):
                case ApplianceEvent.STARTED:
                    log.info("started (%.0f W)", watts)
                case ApplianceEvent.DONE:
                    log.info("DONE (idle %s min at %.0f W)", cfg.idle_minutes, watts)
                    await run_hook(cfg.notify, "notify", cfg.hook_timeout)
                case None:
                    pass
        await sleep_until_next(cycle, cfg.interval)
