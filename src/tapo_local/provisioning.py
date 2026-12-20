"""BLE provisioning helpers: the plug's Wi-Fi scan, the join request, status polling, and the
pure selection logic used by ``tapo setup``."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any

from tapo_local.errors import TapoError
from tapo_local.protocol.codec import b64e, check_response, decode_b64_fields
from tapo_local.transport.ble import BleConfig, BleTransport, FoundPlug

log = logging.getLogger(__name__)

# get_wifi_conn_status values that mean "still trying"
PENDING_STATUSES = frozenset({None, "", "connecting", "doing", "wait", "scanning"})
OPEN_KEY_TYPES = frozenset({"none", "open", ""})


@dataclass(frozen=True)
class Network:
    ssid: str
    key_type: str
    signal_level: int | None = None
    channel: int | None = None
    bssid: str | None = None

    @property
    def is_open(self) -> bool:
        return self.key_type.lower() in OPEN_KEY_TYPES

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Network:
        return cls(
            ssid=str(d.get("ssid", "")),
            key_type=str(d.get("key_type", "")),
            signal_level=d.get("signal_level"),
            channel=d.get("channel"),
            bssid=d.get("bssid"),
        )


class SelectionError(TapoError):
    """A pre-selected plug or network (from a flag) was not found."""


def select_plug(found: Sequence[FoundPlug], address: str | None) -> FoundPlug | None:
    """The plug named by ``address`` (raises if absent), else None so the caller asks."""
    if address is None:
        return None
    for p in found:
        if p.address.lower() == address.lower():
            return p
    raise SelectionError(f"no plug with address {address} found in setup mode")


def require_plug(found: Sequence[FoundPlug], address: str) -> FoundPlug:
    plug = select_plug(found, address)
    if plug is None:  # pragma: no cover - select_plug raises for a missing address
        raise SelectionError(f"no plug with address {address} found in setup mode")
    return plug


def select_network(networks: Sequence[Network], ssid: str | None) -> Network | None:
    """The scanned network named ``ssid``, or None (hidden network or ask the user)."""
    if ssid is None:
        return None
    return next((n for n in networks if n.ssid == ssid), None)


async def scan_networks(dev: BleTransport, cfg: BleConfig) -> list[Network]:
    """Networks the plug can see (2.4 GHz only), strongest first, de-duplicated by SSID."""
    raw: list[dict[str, Any]] = []
    start = 0
    while True:
        res = check_response(
            await dev.call(
                "get_wireless_scan_info",
                {"start_index": start, "refresh": 1 if start == 0 else 0},
                timeout=cfg.slow_call_timeout,
            ),
            "get_wireless_scan_info",
        )
        page = res.get("ap_list") or []
        raw += decode_b64_fields(page)
        start += len(page)
        if not page or start >= res.get("sum", start):
            break
    best: dict[str, Network] = {}
    for n in map(Network.from_json, raw):
        if n.ssid and (
            n.ssid not in best or (n.signal_level or 0) > (best[n.ssid].signal_level or 0)
        ):
            best[n.ssid] = n
    return sorted(best.values(), key=lambda n: -(n.signal_level or 0))


async def send_wifi_credentials(
    dev: BleTransport, cfg: BleConfig, ssid: str, password: str, key_type: str
) -> None:
    params = {
        "ssid": b64e(ssid.encode()),
        "password": b64e(password.encode()),
        "key_type": key_type,
    }
    check_response(
        await dev.call("set_wifi_info", params, timeout=cfg.slow_call_timeout), "set_wifi_info"
    )


async def poll_join_status(
    dev: BleTransport, polls: int, interval: float
) -> AsyncIterator[dict[str, Any] | None]:
    """Yield successive get_wifi_conn_status results; ``None`` means the plug went quiet,
    which usually means it joined Wi-Fi and left BLE setup mode. Stops at a final status."""
    for _ in range(polls):
        await asyncio.sleep(interval)
        try:
            st = check_response(await dev.call("get_wifi_conn_status"), "get_wifi_conn_status")
        except (TapoError, TimeoutError, OSError) as e:
            log.debug("status unavailable: %s", e)
            yield None
            return
        st = decode_b64_fields(st)
        yield st
        if st.get("status") not in PENDING_STATUSES:
            return
