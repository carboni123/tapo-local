from __future__ import annotations

import asyncio
from typing import Any

from tapo_local.provisioning import classify_status, usable_ip, wait_for_join


class FakeBle:
    """Scripted plug: each get_wifi_conn_status call returns the next status."""

    mac = "AA-BB-CC-DD-EE-FF"

    def __init__(self, statuses: list[Any], ip_after: int | None = None) -> None:
        self.statuses = statuses
        self.ip_after = ip_after  # device_info reports an IP from this status poll on
        self.polls = 0
        self.info_calls = 0

    async def call(self, method: str, params: Any = None, timeout: Any = None) -> dict[str, Any]:
        if method == "get_wifi_conn_status":
            if self.polls >= len(self.statuses):
                raise TimeoutError("plug left BLE")
            st = self.statuses[self.polls]
            self.polls += 1
            return {"error_code": 0, "result": st if isinstance(st, dict) else {"status": st}}
        if method == "get_device_info":
            self.info_calls += 1
            ready = self.ip_after is not None and self.polls >= self.ip_after
            return {
                "error_code": 0,
                "result": {
                    "ip": "192.168.1.42" if ready else "0.0.0.0",
                    "mac": "AA-BB-CC-DD-EE-FF",
                },
            }
        raise AssertionError(method)


def run(dev: FakeBle, polls: int = 10):  # type: ignore[no-untyped-def]
    seen: list[str | None] = []
    r = asyncio.run(wait_for_join(dev, polls, 0, on_status=seen.append))  # type: ignore[arg-type]
    return r, seen


def test_waits_through_config_ip_until_ip_assigned() -> None:
    dev = FakeBle(["connecting", "config_ip", "config_ip", "config_ip"], ip_after=3)
    r, seen = run(dev)
    assert r.ip == "192.168.1.42" and r.connected and not r.failed
    assert seen == ["connecting", "config_ip", "config_ip"]
    assert dev.info_calls == 2  # not asked while still "connecting"


def test_ip_reported_in_status_itself() -> None:
    r, _ = run(FakeBle([{"status": "connected", "ip": "10.0.0.7"}]))
    assert r.ip == "10.0.0.7" and r.connected


def test_success_status_then_device_info() -> None:
    r, _ = run(FakeBle(["connecting", "connected"], ip_after=2))
    assert r.ip == "192.168.1.42"


def test_failure_status() -> None:
    r, _ = run(FakeBle(["connecting", "wrong_password"]))
    assert r.failed and not r.connected and r.ip is None


def test_plug_leaves_ble_without_ip() -> None:
    r, _ = run(FakeBle(["connecting", "config_ip"]))
    assert r.left_ble and r.ip is None and r.status == "config_ip"
    assert r.mac == "AA-BB-CC-DD-EE-FF"


def test_gives_up_after_polls() -> None:
    r, _ = run(FakeBle(["config_ip"] * 5), polls=3)
    assert not r.left_ble and r.ip is None and not r.connected


def test_helpers() -> None:
    assert usable_ip("192.168.0.5") == "192.168.0.5"
    assert usable_ip("0.0.0.0") is None
    assert usable_ip("169.254.1.1") is None
    assert usable_ip("") is None and usable_ip(None) is None
    assert classify_status("config_ip") == "pending"
    assert classify_status("CONNECTED") == "success"
    assert classify_status("auth_failed") == "failure"
