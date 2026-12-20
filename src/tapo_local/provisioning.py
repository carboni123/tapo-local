"""BLE provisioning helpers: the plug's Wi-Fi scan, the join request, status polling, and the
pure selection logic used by ``tapo setup``."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from tapo_local.errors import TapoError
from tapo_local.protocol.codec import b64e, check_response, decode_b64_fields
from tapo_local.transport.ble import BleConfig, BleTransport, FoundPlug

log = logging.getLogger(__name__)

# get_wifi_conn_status values. Anything not known to be final counts as "still trying" (e.g.
# "config_ip" = associated, waiting for DHCP); words in FAILURE_HINTS mark a failure.
SUCCESS_STATUSES = frozenset({"connected", "success", "ok", "done", "finished", "complete"})
EARLY_STATUSES = frozenset({"", "connecting", "doing", "wait", "scanning"})
FAILURE_HINTS = ("fail", "error", "wrong", "refused", "not_found", "timeout", "auth")
IP_KEYS = ("ip", "ip_addr", "ipaddr", "ip_address")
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


def usable_ip(value: Any) -> str | None:
    """``value`` if it is a real IPv4 address (not empty / 0.0.0.0 / link-local)."""
    try:
        ip = ipaddress.ip_address(str(value))
    except ValueError:
        return None
    if ip.is_unspecified or ip.is_link_local or ip.is_loopback:
        return None
    return str(ip)


def ip_from(result: dict[str, Any]) -> str | None:
    return next((ip for k in IP_KEYS if (ip := usable_ip(result.get(k))) is not None), None)


def classify_status(status: Any) -> str:
    """'success', 'failure' or 'pending' for a get_wifi_conn_status ``status`` value."""
    text = str(status or "").lower()
    if text in SUCCESS_STATUSES:
        return "success"
    if any(h in text for h in FAILURE_HINTS):
        return "failure"
    return "pending"


@dataclass
class JoinResult:
    status: str | None = None  # last status the plug reported
    ip: str | None = None
    mac: str | None = None
    left_ble: bool = False  # the plug stopped answering over Bluetooth
    failed: bool = False

    @property
    def connected(self) -> bool:
        return not self.failed and (
            self.ip is not None or classify_status(self.status) == "success"
        )


async def wait_for_join(
    dev: BleTransport,
    polls: int,
    interval: float,
    on_status: Callable[[str | None], None] | None = None,
) -> JoinResult:
    """Poll the join until the plug has an IP, reports a final status, or leaves Bluetooth.

    Once the plug is past the early "connecting" stages (e.g. "config_ip" while DHCP runs),
    each poll also reads get_device_info, whose "ip" is set as soon as it has a lease.
    """
    result = JoinResult(mac=dev.mac)
    for _ in range(polls):
        await asyncio.sleep(interval)
        try:
            st = check_response(await dev.call("get_wifi_conn_status"), "get_wifi_conn_status")
        except (TapoError, TimeoutError, OSError) as e:
            log.debug("status unavailable: %s", e)
            result.left_ble = True
            return result
        st = decode_b64_fields(st)
        log.debug("wifi status: %s", st)
        result.status = st.get("status")
        if on_status is not None:
            on_status(result.status)
        result.ip = ip_from(st)
        kind = classify_status(result.status)
        if kind == "failure":
            result.failed = True
            return result
        if result.ip is None and (
            kind == "success" or str(result.status or "") not in EARLY_STATUSES
        ):
            try:
                info = decode_b64_fields(
                    check_response(await dev.call("get_device_info"), "get_device_info")
                )
            except (TapoError, TimeoutError, OSError) as e:
                log.debug("device info unavailable: %s", e)
            else:
                result.ip = ip_from(info)
                result.mac = info.get("mac") or result.mac
        if result.ip is not None or kind == "success":
            return result
    return result
