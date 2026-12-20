"""``TapoPlug``: a friendly, auto-reconnecting async API over the HTTP transport.

    async with TapoPlug("192.168.0.100") as plug:
        print(await plug.is_on(), await plug.power_w())

The plug's session expires ~15 min after login; ``call`` transparently re-handshakes and
retries (per :class:`RetryPolicy`) when the session drops.
"""

from __future__ import annotations

import asyncio
import json
import logging
import struct
import time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Self

import aiohttp
from cryptography.exceptions import InvalidTag

from tapo_local.errors import HandshakeError, TransportError
from tapo_local.models import EnergyInterval, EnergyUsage, LedRule, RunningInfo
from tapo_local.protocol.codec import (
    JsonDict,
    b64e,
    check_response,
    decode_b64_fields,
    error_code,
)
from tapo_local.protocol.constants import SessionErrorCode
from tapo_local.transport.http import (
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    HttpTransport,
    new_client_session,
)

log = logging.getLogger(__name__)

# Errors that mean "the connection or the session key went bad": reconnect and retry.
_RETRYABLE: tuple[type[BaseException], ...] = (
    aiohttp.ClientError,
    asyncio.TimeoutError,
    OSError,  # includes ConnectionError and socket-level failures
    InvalidTag,  # stale session key -> AES-CCM authentication fails
    json.JSONDecodeError,
    struct.error,
    TransportError,
)
_RETRYABLE_CALL: tuple[type[BaseException], ...] = (*_RETRYABLE, HandshakeError)
_SESSION_ERRORS = frozenset(int(c) for c in SessionErrorCode)


def _describe(e: BaseException) -> str:
    return str(e) or type(e).__name__  # e.g. TimeoutError() has an empty message


DEFAULT_HISTORY_WINDOW = timedelta(days=1)


@dataclass(frozen=True)
class RetryPolicy:
    attempts: int = 2
    backoff_s: float = 0.5
    session_error_codes: frozenset[int] = field(default=_SESSION_ERRORS)


class TapoPlug:
    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        timeout: float = DEFAULT_TIMEOUT,
        retry: RetryPolicy | None = None,
    ) -> None:
        self.host, self.port, self.timeout = host, port, timeout
        self.retry = retry or RetryPolicy()
        self._http_session: aiohttp.ClientSession | None = None
        self._transport: HttpTransport | None = None

    def __repr__(self) -> str:
        return f"TapoPlug({self.host!r}, port={self.port})"

    # -- connection lifecycle -----------------------------------------------------------

    async def connect(self) -> Self:
        await self._ensure_transport(fresh=True)
        return self

    async def _ensure_transport(self, fresh: bool = False) -> HttpTransport:
        if self._transport is not None and not fresh:
            return self._transport
        if self._http_session is None:
            self._http_session = new_client_session(self.timeout)
        transport = HttpTransport(self._http_session, self.host, self.port)
        try:
            await transport.handshake()
        except _RETRYABLE as e:
            raise TransportError(
                f"cannot reach plug at {self.host}:{self.port}: {_describe(e)}"
            ) from e
        self._transport = transport
        return transport

    async def close(self) -> None:
        if self._http_session is not None:
            await self._http_session.close()
        self._http_session, self._transport = None, None

    async def __aenter__(self) -> Self:
        try:
            return await self.connect()
        except BaseException:
            await self.close()
            raise

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def call(self, method: str, params: JsonDict | None = None) -> JsonDict:
        """Send a raw command; reconnect and retry on a dropped or expired session."""
        last: BaseException | None = None
        for attempt in range(1, self.retry.attempts + 1):
            final = attempt == self.retry.attempts
            try:
                transport = await self._ensure_transport()
                resp = await transport.call(method, params)
            except _RETRYABLE_CALL as e:
                last = e
                log.debug("call %s attempt %d failed: %r", method, attempt, e)
                self._transport = None
                if final:
                    break
                await asyncio.sleep(self.retry.backoff_s)
                continue
            if not final and error_code(resp) in self.retry.session_error_codes:
                log.debug("session error %s on %s; re-handshaking", error_code(resp), method)
                self._transport = None
                continue
            return resp
        reason = _describe(last) if last else "?"
        raise TransportError(
            f"{method} failed after {self.retry.attempts} attempts: {reason}"
        ) from last

    async def request(self, method: str, params: JsonDict | None = None) -> JsonDict:
        """Like :meth:`call`, but return only ``result``; raise DeviceError on error_code."""
        return check_response(await self.call(method, params), method)

    async def _result(
        self, method: str, params: JsonDict | None = None, what: str = ""
    ) -> JsonDict:
        return check_response(await self.call(method, params), what or method)

    # -- device state -------------------------------------------------------------------

    async def components(self) -> list[JsonDict]:
        comps: list[JsonDict] = (await self._result("component_nego")).get("component_list", [])
        return comps

    async def info(self) -> JsonDict:
        info: JsonDict = decode_b64_fields(await self._result("get_device_info"))
        return info

    async def running_info(self) -> RunningInfo:
        return RunningInfo.from_json(await self._result("get_device_running_info"))

    async def is_on(self) -> bool:
        return (await self.running_info()).device_on

    async def set_on(self, on: bool) -> None:
        await self._result("set_device_info", {"device_on": on}, "turn_on" if on else "turn_off")

    async def turn_on(self) -> None:
        await self.set_on(True)

    async def turn_off(self) -> None:
        await self.set_on(False)

    async def toggle(self) -> bool:
        new = not await self.is_on()
        await self.set_on(new)
        return new

    async def set_nickname(self, name: str) -> None:
        await self._result("set_device_info", {"nickname": b64e(name.encode())}, "set_nickname")

    async def reboot(self) -> None:
        await self._result("device_reboot", None, "reboot")

    async def device_time(self) -> JsonDict:
        return await self._result("get_device_time")

    # -- energy monitoring --------------------------------------------------------------

    async def power_w(self) -> float:
        """Instantaneous power draw in watts."""
        return float((await self._result("get_current_power"))["current_power"])

    async def energy(self) -> EnergyUsage:
        return EnergyUsage.from_json(await self._result("get_energy_usage"))

    async def usage(self) -> JsonDict:
        """time_usage / power_usage / saved_power over today / past7 / past30."""
        return await self._result("get_device_usage")

    async def energy_history(
        self,
        interval: EnergyInterval = EnergyInterval.HOURLY,
        start_ts: int | None = None,
        end_ts: int | None = None,
    ) -> JsonDict:
        """Historical energy buckets (Wh). Defaults to the last 24 h."""
        if end_ts is None:
            end_ts = int(time.time())
        if start_ts is None:
            start_ts = end_ts - int(DEFAULT_HISTORY_WINDOW.total_seconds())
        return await self._result(
            "get_energy_data",
            {"start_timestamp": start_ts, "end_timestamp": end_ts, "interval": int(interval)},
        )

    # -- protection ---------------------------------------------------------------------

    async def overload_protection(self) -> JsonDict:
        return await self._result("get_protection_power")

    async def set_overload_protection(self, watts: int, enabled: bool = True) -> None:
        await self._result(
            "set_protection_power",
            {"protection_power": int(watts), "enabled": enabled},
            "set_overload_protection",
        )

    async def max_power(self) -> int:
        return int((await self._result("get_max_power"))["max_power"])

    # -- LED ----------------------------------------------------------------------------

    async def led(self) -> JsonDict:
        return await self._result("get_led_info")

    async def set_led(
        self,
        on: bool | None = None,
        rule: LedRule | None = None,
        night_start_min: int | None = None,
        night_end_min: int | None = None,
    ) -> None:
        """Set LED state/rule. Night-mode times are minutes since local midnight."""
        params: dict[str, Any] = {}
        if on is not None:
            params["led_status"] = on
        if rule is not None:
            params["led_rule"] = str(rule)
        if night_start_min is not None and night_end_min is not None:
            params["night_mode"] = {
                "night_mode_type": "custom",
                "start_time": night_start_min,
                "end_time": night_end_min,
            }
        await self._result("set_led_info", params, "set_led")

    # -- timers -------------------------------------------------------------------------

    async def auto_off(self) -> JsonDict:
        return await self._result("get_auto_off_config")

    async def set_auto_off(self, enable: bool, delay_min: int | None = None) -> None:
        params: dict[str, Any] = {"enable": enable}
        if delay_min is not None:
            params["delay_min"] = int(delay_min)
        await self._result("set_auto_off_config", params, "set_auto_off")

    async def countdown(self) -> JsonDict:
        return await self._result("get_countdown_rules")

    async def set_countdown(self, delay_s: int, turn_on: bool) -> None:
        """Switch the relay on/off after ``delay_s`` seconds (single on-device rule)."""
        rule = {"enable": True, "delay": int(delay_s), "desired_states": {"on": turn_on}}
        await self._result("add_countdown_rule", rule, "set_countdown")

    async def clear_countdown(self) -> None:
        await self._result("remove_countdown_rules", {"remove_all": True}, "clear_countdown")

    # -- schedule / antitheft (read-only) -----------------------------------------------

    async def schedules(self, start_index: int = 0) -> JsonDict:
        return await self._result("get_schedule_rules", {"start_index": start_index})

    async def antitheft(self) -> JsonDict:
        return await self._result("get_antitheft_rules")
