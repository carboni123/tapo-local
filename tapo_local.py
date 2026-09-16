"""tapo_local -- a small, cloud-free local API for Tapo TPAP plugs (P110, P115, ...).

Wraps the reverse-engineered TPAP/SPAKE2+ HTTP client (tapo_ip / tapo_tpap) in a friendly,
auto-reconnecting async class so example scripts stay short. No TP-Link account, no cloud,
no python-kasa -- the setup passcode is derived from the plug's MAC.

    import asyncio
    from tapo_local import TapoPlug

    async def main():
        async with TapoPlug("192.168.0.100") as plug:
            print(await plug.is_on(), await plug.power_w())
            await plug.turn_off()

    asyncio.run(main())

The plug's session token expires ~15 min after login, so this class transparently
re-handshakes and retries a call once whenever the session drops -- fine for long-running
dashboards and watchdogs.
"""

from __future__ import annotations

import asyncio
import struct
import time

import aiohttp

import tapo_tpap as tp
from tapo_ip import TapoHttp


class TapoError(RuntimeError):
    pass


class TapoPlug:
    def __init__(self, ip: str, port: int = 80, verbose: bool = False):
        self.ip, self.port = ip, port
        tp.VERBOSE = tp.VERBOSE or verbose
        self._session: aiohttp.ClientSession | None = None
        self._http: TapoHttp | None = None

    # -- connection lifecycle -------------------------------------------------

    async def connect(self) -> "TapoPlug":
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=15),
                connector=aiohttp.TCPConnector(limit=1, force_close=False),
            )
        self._http = TapoHttp(self._session, self.ip, self.port)
        await self._http.handshake()
        return self

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session, self._http = None, None

    async def __aenter__(self):
        return await self.connect()

    async def __aexit__(self, *exc):
        await self.close()

    async def call(self, method: str, params=None):
        """Raw command with one transparent reconnect+retry on session drop/expiry."""
        for attempt in (1, 2):
            try:
                if self._http is None:
                    await self.connect()
                resp = await self._http.call(method, params)
                if resp.get("error_code", 0) != 0 and attempt == 1 and resp.get("error_code") in (-1301, -1302, 9999, 1002):
                    await self.connect()  # looks like an auth/session error -> re-login and retry
                    continue
                return resp
            except (aiohttp.ClientError, asyncio.TimeoutError, ConnectionError, struct.error, ValueError):
                if attempt == 2:
                    raise
                await asyncio.sleep(0.5)
                self._http = None  # force re-handshake
        raise TapoError("unreachable")

    async def _result(self, method: str, params=None, what: str | None = None) -> dict:
        r = await self.call(method, params)
        if r.get("error_code", 0) != 0:
            raise TapoError(f"{what or method} failed: {r}")
        return r.get("result") or {}

    # -- device state ---------------------------------------------------------

    async def components(self) -> list[dict]:
        return (await self._result("component_nego"))["component_list"]

    async def info(self) -> dict:
        return tp.decode_b64_fields(await self._result("get_device_info"))

    async def running_info(self) -> dict:
        return await self._result("get_device_running_info")

    async def is_on(self) -> bool:
        return bool((await self.running_info())["device_on"])

    async def turn_on(self) -> None:
        await self._result("set_device_info", {"device_on": True}, "turn_on")

    async def turn_off(self) -> None:
        await self._result("set_device_info", {"device_on": False}, "turn_off")

    async def toggle(self) -> bool:
        new = not await self.is_on()
        await self._result("set_device_info", {"device_on": new}, "toggle")
        return new

    async def set_nickname(self, name: str) -> None:
        import base64
        await self._result("set_device_info", {"nickname": base64.b64encode(name.encode()).decode()}, "set_nickname")

    async def reboot(self) -> None:
        await self._result("device_reboot", None, "reboot")

    # -- energy monitoring ----------------------------------------------------

    async def power_w(self) -> float:
        """Instantaneous power draw in watts (get_current_power.current_power)."""
        return float((await self._result("get_current_power"))["current_power"])

    async def energy(self) -> dict:
        """Runtime + energy totals: today/month runtime (min), energy (Wh and mWh), charge."""
        return await self._result("get_energy_usage")

    async def usage(self) -> dict:
        """time_usage / power_usage / saved_power over today / past7 / past30."""
        return await self._result("get_device_usage")

    async def energy_history(self, interval: int = 60, start_ts: int | None = None,
                             end_ts: int | None = None) -> dict:
        """Historical energy buckets. interval=60 -> hourly (24 pts), 1440 -> daily.
        Defaults to the last 24 h."""
        end_ts = end_ts or int(time.time())
        start_ts = start_ts or end_ts - 86400
        return await self._result("get_energy_data",
                                  {"start_timestamp": start_ts, "end_timestamp": end_ts, "interval": interval})

    # -- protection (overload / overcurrent / overheat / charging) -----------

    async def protection_status(self) -> dict:
        r = await self.running_info()
        return {k: r.get(k) for k in ("overheat_status", "power_protection_status",
                                      "overcurrent_status", "charging_status")}

    async def overload_protection(self) -> dict:
        return await self._result("get_protection_power")

    async def set_overload_protection(self, watts: int, enabled: bool = True) -> None:
        await self._result("set_protection_power", {"protection_power": int(watts), "enabled": enabled},
                           "set_overload_protection")

    async def max_power(self) -> int:
        return int((await self._result("get_max_power"))["max_power"])

    # -- LED ------------------------------------------------------------------

    async def led(self) -> dict:
        return await self._result("get_led_info")

    async def set_led(self, on: bool | None = None, rule: str | None = None,
                      night_mode: dict | None = None) -> None:
        """rule: 'always' | 'never' | 'night_mode'. night_mode: {'night_mode_type','start_time','end_time'}."""
        params: dict = {}
        if on is not None:
            params["led_status"] = on
        if rule is not None:
            params["led_rule"] = rule
        if night_mode is not None:
            params["night_mode"] = night_mode
        await self._result("set_led_info", params, "set_led")

    # -- timers: auto-off + countdown ----------------------------------------

    async def auto_off(self) -> dict:
        return await self._result("get_auto_off_config")

    async def set_auto_off(self, enable: bool, delay_min: int | None = None) -> None:
        params: dict = {"enable": enable}
        if delay_min is not None:
            params["delay_min"] = int(delay_min)
        await self._result("set_auto_off_config", params, "set_auto_off")

    async def countdown(self) -> dict:
        return await self._result("get_countdown_rules")

    async def set_countdown(self, delay_s: int, turn_on: bool) -> None:
        """Turn the relay on/off after delay_s seconds (single rule)."""
        rule = {"enable": True, "delay": int(delay_s), "desired_states": {"on": bool(turn_on)}}
        await self._result("add_countdown_rule", rule, "set_countdown")

    async def clear_countdown(self) -> None:
        await self._result("remove_countdown_rules", {"remove_all": True}, "clear_countdown")

    # -- schedule / antitheft (advanced) -------------------------------------

    async def schedules(self, start_index: int = 0) -> dict:
        return await self._result("get_schedule_rules", {"start_index": start_index})

    async def antitheft(self) -> dict:
        return await self._result("get_antitheft_rules")

    async def device_time(self) -> dict:
        return await self._result("get_device_time")


async def quick(ip: str, method: str, params=None):
    async with TapoPlug(ip) as p:
        return await p.call(method, params)
