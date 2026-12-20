"""Grid-power outage detector: a Tapo plug on raw mains as a liveness sensor.

The plug sits on a NON-UPS outlet; this monitor, the router and the AP sit on the UPS. When
the grid fails, the plug goes silent while this host keeps its network path:

    plug unreachable for N probes AND internet reachable    -> OUTAGE        -> on_outage
    plug unreachable for N probes AND internet unreachable  -> NETWORK_LOSS  -> on_network_loss
    plug reachable again after either                       -> RESTORED      -> on_restore

The internet cross-check stops a Wi-Fi / AP hiccup from being mistaken for a grid outage.
Only TCP/ICMP liveness is used; no plug credentials are needed.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from tapo_local.hooks import DEFAULT_HOOK_TIMEOUT_S, run_hook
from tapo_local.monitors._loop import sleep_until_next
from tapo_local.probes import DEFAULT_INTERNET_PROBES, Endpoint, host_alive, internet_alive

log = logging.getLogger(__name__)


class GridState(StrEnum):
    UP = "UP"
    OUTAGE = "OUTAGE"
    NETWORK_LOSS = "NETWORK_LOSS"


class GridEvent(StrEnum):
    MISS = "miss"
    TRANSIENT_RECOVERY = "transient_recovery"
    OUTAGE = "outage"
    NETWORK_LOSS = "network_loss"
    RESTORED = "restored"


@dataclass
class GridMonitor:
    fail_threshold: int
    state: GridState = GridState.UP
    misses: int = 0

    def needs_internet_check(self, plug_up: bool) -> bool:
        return not plug_up and self.state is GridState.UP and self.misses + 1 >= self.fail_threshold

    def observe(self, plug_up: bool, internet_up: bool | None = None) -> GridEvent | None:
        if plug_up:
            prev_state, prev_misses = self.state, self.misses
            self.state, self.misses = GridState.UP, 0
            if prev_state is not GridState.UP:
                return GridEvent.RESTORED
            return GridEvent.TRANSIENT_RECOVERY if prev_misses else None
        self.misses += 1
        if self.state is GridState.UP and self.misses >= self.fail_threshold:
            if internet_up is None:
                raise ValueError("internet_up is required once the threshold is reached")
            if internet_up:
                self.state = GridState.OUTAGE
                return GridEvent.OUTAGE
            self.state = GridState.NETWORK_LOSS
            return GridEvent.NETWORK_LOSS
        return GridEvent.MISS


@dataclass(frozen=True)
class GridConfig:
    plug_host: str
    plug_port: int = 80
    interval: float = 5.0
    timeout: float = 2.0
    fail_threshold: int = 3
    on_outage: str | None = None
    on_restore: str | None = None
    on_network_loss: str | None = None
    hook_timeout: float = DEFAULT_HOOK_TIMEOUT_S
    internet_probes: Sequence[Endpoint] = field(default=DEFAULT_INTERNET_PROBES)


PlugProbe = Callable[[], Awaitable[bool]]


async def run(cfg: GridConfig, plug_probe: PlugProbe | None = None) -> None:
    async def default_plug_probe() -> bool:
        return await host_alive(cfg.plug_host, cfg.plug_port, cfg.timeout)

    async def net() -> bool:
        return await internet_alive(cfg.timeout, cfg.internet_probes)

    probe = plug_probe or default_plug_probe
    log.info(
        "watching plug %s:%s every %ss; outage after %d misses (~%.0fs)",
        cfg.plug_host,
        cfg.plug_port,
        cfg.interval,
        cfg.fail_threshold,
        cfg.fail_threshold * cfg.interval,
    )
    if await probe():
        log.info("plug reachable at startup; baseline OK")
    else:
        log.warning("plug NOT reachable at startup: check the IP and that it is on mains power")
    if not await net():
        log.warning("internet NOT reachable at startup: failover would not be possible now")

    mon = GridMonitor(cfg.fail_threshold)
    while True:
        cycle = time.monotonic()
        up = await probe()
        internet = await net() if mon.needs_internet_check(up) else None
        prev = mon.state
        match mon.observe(up, internet):
            case GridEvent.MISS:
                log.warning("plug miss %d/%d", mon.misses, cfg.fail_threshold)
            case GridEvent.TRANSIENT_RECOVERY:
                log.info("plug recovered (transient)")
            case GridEvent.OUTAGE:
                log.critical("GRID OUTAGE: plug silent, internet up; running on UPS -> failover")
                await run_hook(cfg.on_outage, "on-outage", cfg.hook_timeout)
            case GridEvent.NETWORK_LOSS:
                log.error("plug silent AND internet down: network loss, failover not attempted")
                await run_hook(cfg.on_network_loss, "on-network-loss", cfg.hook_timeout)
            case GridEvent.RESTORED:
                log.info("plug reachable again after %s: power/network restored", prev)
                await run_hook(cfg.on_restore, "on-restore", cfg.hook_timeout)
            case None:
                pass
        await sleep_until_next(cycle, cfg.interval)
