from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest

import tapo_local.client as client_mod

Handler = Callable[[str, dict[str, Any] | None], dict[str, Any]]


class FakePlugState:
    """Device state shared by every FakeTransport instance (they're recreated on reconnect)."""

    def __init__(self) -> None:
        self.device_on = False
        self.handshakes = 0
        self.calls: list[tuple[str, dict[str, Any] | None]] = []
        self.fail_next: list[BaseException | dict[str, Any]] = []
        self.unreachable = False

    def handle(self, method: str, params: dict[str, Any] | None) -> dict[str, Any]:
        if method == "set_device_info" and params and "device_on" in params:
            self.device_on = params["device_on"]
            return {"error_code": 0}
        results: dict[str, dict[str, Any]] = {
            "get_device_info": {"model": "P110", "nickname": "TGFtcA==", "ssid": "SG9tZQ=="},
            "get_device_running_info": {
                "device_on": self.device_on,
                "on_time": 42,
                "rssi": -50,
                "signal_level": 3,
                "overheat_status": "normal",
                "overcurrent_status": "normal",
                "power_protection_status": "normal",
                "charging_status": "normal",
            },
            "get_current_power": {"current_power": 12.5},
            "get_energy_usage": {
                "today_energy_mwh": 1500,
                "month_energy_mwh": 42000,
                "today_runtime": 30,
                "month_runtime": 900,
            },
            "get_energy_data": {"data": [1, 2, 3]},
            "get_max_power": {"max_power": 3500},
        }
        if method in results:
            return {"error_code": 0, "result": results[method]}
        return {"error_code": 0, "result": {}}


class FakeSession:
    async def close(self) -> None:
        pass


@pytest.fixture
def fake_plug(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakePlugState]:
    st = FakePlugState()

    class FakeTransport:
        def __init__(self, session: Any, host: str, port: int = 80) -> None:
            self.host = host

        async def handshake(self) -> None:
            if st.unreachable:
                raise OSError("no route to host")
            st.handshakes += 1

        async def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            st.calls.append((method, params))
            if st.fail_next:
                f = st.fail_next.pop(0)
                if isinstance(f, BaseException):
                    raise f
                return f
            return st.handle(method, params)

    monkeypatch.setattr(client_mod, "HttpTransport", FakeTransport)
    monkeypatch.setattr(client_mod, "new_client_session", lambda timeout: FakeSession())
    yield st
