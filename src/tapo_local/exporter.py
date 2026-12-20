"""Prometheus exporter: polls one or more plugs and serves gauges labelled by ``plug``.

Needs the optional ``exporter`` extra (prometheus-client).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from tapo_local.client import TapoPlug
from tapo_local.config import PlugTarget
from tapo_local.errors import MissingExtraError, TapoError

log = logging.getLogger(__name__)

DEFAULT_LISTEN_HOST = "127.0.0.1"
DEFAULT_LISTEN_PORT = 9110

# name -> help text; every gauge carries a single "plug" label
GAUGES: dict[str, str] = {
    "tapo_up": "1 if the last poll of the plug succeeded",
    "tapo_power_watts": "Instantaneous power draw in watts",
    "tapo_energy_today_wh": "Energy used today in watt-hours",
    "tapo_energy_month_wh": "Energy used this month in watt-hours",
    "tapo_relay_on": "1 if the relay is switched on",
    "tapo_wifi_rssi_dbm": "Wi-Fi signal strength in dBm",
    "tapo_overheated": "1 if the plug reports an overheat condition",
}


def _prom() -> Any:
    try:
        import prometheus_client
    except ImportError as e:
        raise MissingExtraError("exporter", "prometheus-client") from e
    return prometheus_client


@dataclass(frozen=True)
class Listen:
    host: str = DEFAULT_LISTEN_HOST
    port: int = DEFAULT_LISTEN_PORT

    @classmethod
    def parse(cls, value: str) -> Listen:
        """``PORT``, ``HOST:PORT`` or ``[V6]:PORT``."""
        if value.isdigit():
            return cls(DEFAULT_LISTEN_HOST, int(value))
        host, sep, port = value.rpartition(":")
        if not sep or not port.isdigit():
            raise ValueError(f"expected [HOST:]PORT, got {value!r}")
        return cls(host.strip("[]") or DEFAULT_LISTEN_HOST, int(port))


class Metrics:
    def __init__(self, registry: Any | None = None) -> None:
        prom = _prom()
        self.registry = registry if registry is not None else prom.REGISTRY
        self.gauges = {
            name: prom.Gauge(name, doc, ["plug"], registry=self.registry)
            for name, doc in GAUGES.items()
        }

    async def poll_once(self, plug: TapoPlug, label: str) -> bool:
        try:
            r = await plug.running_info()
            e = await plug.energy()
            watts = await plug.power_w()
        except TapoError as ex:
            log.warning("poll %s failed: %s", label, ex)
            self.gauges["tapo_up"].labels(label).set(0)
            for name, g in self.gauges.items():
                if name != "tapo_up":
                    with contextlib.suppress(KeyError):
                        g.remove(label)
            return False
        values = {
            "tapo_up": 1,
            "tapo_power_watts": watts,
            "tapo_energy_today_wh": e.today_wh,
            "tapo_energy_month_wh": e.month_wh,
            "tapo_relay_on": int(r.device_on),
            "tapo_overheated": int(r.overheated),
        }
        if r.rssi_dbm is not None:
            values["tapo_wifi_rssi_dbm"] = r.rssi_dbm
        for name, v in values.items():
            self.gauges[name].labels(label).set(v)
        return True


async def _poll_forever(metrics: Metrics, target: PlugTarget, interval: float) -> None:
    plug = TapoPlug(target.host, port=target.port, timeout=target.timeout)
    try:
        while True:
            await metrics.poll_once(plug, target.label)
            await asyncio.sleep(interval)
    finally:
        await plug.close()


async def serve(targets: Sequence[PlugTarget], listen: Listen, interval: float) -> None:
    prom = _prom()
    metrics = Metrics()
    prom.start_http_server(listen.port, addr=listen.host, registry=metrics.registry)
    log.info(
        "serving metrics on http://%s:%d/metrics for %s",
        listen.host,
        listen.port,
        ", ".join(t.label for t in targets),
    )
    await asyncio.gather(*(_poll_forever(metrics, t, interval) for t in targets))
