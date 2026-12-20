from __future__ import annotations

import asyncio

import pytest
from cryptography.exceptions import InvalidTag

from tapo_local import DeviceError, RetryPolicy, TapoPlug, TransportError
from tapo_local.models import EnergyInterval

FAST = RetryPolicy(attempts=2, backoff_s=0)


def run(coro):  # type: ignore[no-untyped-def]
    return asyncio.run(coro)


def test_basic_calls(fake_plug) -> None:  # type: ignore[no-untyped-def]
    async def go() -> None:
        async with TapoPlug("h", retry=FAST) as p:
            assert await p.power_w() == 12.5
            assert (await p.info())["nickname"] == "Lamp"
            assert await p.toggle() is True
            e = await p.energy()
            assert (e.today_wh, e.month_wh) == (1.5, 42.0)

    run(go())


def test_reconnects_on_stale_key(fake_plug) -> None:  # type: ignore[no-untyped-def]
    fake_plug.fail_next = [InvalidTag()]

    async def go() -> float:
        async with TapoPlug("h", retry=FAST) as p:
            return await p.power_w()

    assert run(go()) == 12.5
    assert fake_plug.handshakes == 2


def test_reconnects_on_session_error_code(fake_plug) -> None:  # type: ignore[no-untyped-def]
    fake_plug.fail_next = [{"error_code": -1301}]

    async def go() -> float:
        async with TapoPlug("h", retry=FAST) as p:
            return await p.power_w()

    assert run(go()) == 12.5
    assert fake_plug.handshakes == 2


def test_gives_up_after_attempts(fake_plug) -> None:  # type: ignore[no-untyped-def]
    fake_plug.fail_next = [OSError("a"), OSError("b")]

    async def go() -> None:
        async with TapoPlug("h", retry=FAST) as p:
            await p.power_w()

    with pytest.raises(TransportError, match="after 2 attempts"):
        run(go())


def test_device_error_is_not_retried(fake_plug) -> None:  # type: ignore[no-untyped-def]
    fake_plug.fail_next = [{"error_code": -1010}]

    async def go() -> None:
        async with TapoPlug("h", retry=FAST) as p:
            await p.power_w()

    with pytest.raises(DeviceError) as ei:
        run(go())
    assert ei.value.code == -1010


def test_unreachable_at_connect(fake_plug) -> None:  # type: ignore[no-untyped-def]
    fake_plug.unreachable = True
    with pytest.raises(TransportError, match="cannot reach"):
        run(TapoPlug("h", retry=FAST).connect())


def test_energy_history_respects_zero_start(fake_plug) -> None:  # type: ignore[no-untyped-def]
    async def go() -> None:
        async with TapoPlug("h", retry=FAST) as p:
            await p.energy_history(EnergyInterval.DAILY, start_ts=0, end_ts=100)

    run(go())
    method, params = fake_plug.calls[-1]
    assert method == "get_energy_data"
    assert params == {"start_timestamp": 0, "end_timestamp": 100, "interval": 1440}
