from __future__ import annotations

import pytest

from tapo_local.monitors.appliance import ApplianceEvent, ApplianceMonitor
from tapo_local.monitors.grid import GridEvent, GridMonitor, GridState
from tapo_local.monitors.internet import InternetEvent, InternetWatchdog
from tapo_local.monitors.server import ServerEvent, ServerWatchdog


def test_grid_outage_then_restore() -> None:
    m = GridMonitor(fail_threshold=3)
    assert m.observe(True) is None
    assert not m.needs_internet_check(False)
    assert m.observe(False) is GridEvent.MISS
    assert m.observe(False) is GridEvent.MISS
    assert m.needs_internet_check(False)
    assert m.observe(False, internet_up=True) is GridEvent.OUTAGE
    assert m.state is GridState.OUTAGE
    # stays in OUTAGE without re-firing or asking for the internet again
    assert not m.needs_internet_check(False)
    assert m.observe(False) is GridEvent.MISS
    assert m.observe(True) is GridEvent.RESTORED
    assert m.state is GridState.UP and m.misses == 0


def test_grid_network_loss_and_transient() -> None:
    m = GridMonitor(fail_threshold=2)
    assert m.observe(False) is GridEvent.MISS
    assert m.observe(True) is GridEvent.TRANSIENT_RECOVERY
    m.observe(False)
    assert m.observe(False, internet_up=False) is GridEvent.NETWORK_LOSS
    assert m.observe(True) is GridEvent.RESTORED


def test_grid_requires_internet_answer_at_threshold() -> None:
    m = GridMonitor(fail_threshold=1)
    with pytest.raises(ValueError):
        m.observe(False)


def test_server_watchdog_cycle_and_cooldown() -> None:
    w = ServerWatchdog(fail_threshold=2, boot_cycles=3)
    assert w.should_probe() and w.observe(False) is ServerEvent.MISS
    assert w.should_probe() and w.observe(False) is ServerEvent.POWER_CYCLE
    assert [w.should_probe() for _ in range(4)] == [False, False, False, True]
    assert w.observe(True) is None
    w.observe(False)
    assert w.observe(True) is ServerEvent.BACK_UP


def test_internet_watchdog_backoff() -> None:
    w = InternetWatchdog(down_after_s=60, min_backoff_s=100, max_backoff_s=300)
    assert w.observe(True, 0) is None
    assert w.observe(False, 0) is InternetEvent.DOWN
    assert w.observe(False, 59) is InternetEvent.DOWN
    assert w.observe(False, 60) is InternetEvent.REBOOT
    assert w.rebooted() == 100
    assert w.observe(False, 1000) is InternetEvent.DOWN  # down timer restarted
    assert w.observe(False, 1060) is InternetEvent.REBOOT
    assert w.rebooted() == 200
    w.observe(False, 2000)
    w.observe(False, 2060)
    assert w.rebooted() == 300  # capped
    assert w.observe(True, 3000) is None  # came back during the post-reboot wait
    assert w.backoff_s == 100  # success resets the backoff
    w.observe(False, 4000)
    assert w.observe(True, 4010) is InternetEvent.RESTORED


def test_appliance_cycle() -> None:
    m = ApplianceMonitor(on_watts=20, idle_watts=5, idle_s=180)
    assert m.observe(3, 0) is None
    assert m.observe(500, 10) is ApplianceEvent.STARTED
    assert m.observe(2, 20) is None
    assert m.observe(300, 100) is None  # back up: idle timer resets
    assert m.observe(2, 110) is None
    assert m.observe(2, 289) is None
    assert m.observe(2, 290) is ApplianceEvent.DONE
    assert m.observe(2, 400) is None


def test_appliance_rejects_bad_thresholds() -> None:
    with pytest.raises(ValueError):
        ApplianceMonitor(on_watts=5, idle_watts=20, idle_s=1)
