from __future__ import annotations

import json
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from tapo_local import __version__
from tapo_local.cli import app
from tapo_local.cli._common import parse_duration, parse_hhmm

runner = CliRunner()
GROUPS = ["energy", "led", "timer", "protection", "setup", "monitor", "exporter", "config"]


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAPO_CONFIG", str(tmp_path / "config.toml"))
    for var in ("TAPO_HOST", "TAPO_PLUG", "TAPO_PORT", "TAPO_OUTPUT"):
        monkeypatch.delenv(var, raising=False)


def test_help_for_every_group() -> None:
    assert runner.invoke(app, ["--help"]).exit_code == 0
    for g in GROUPS:
        r = runner.invoke(app, [g, "--help"])
        assert r.exit_code == 0, (g, r.output)


def test_version() -> None:
    r = runner.invoke(app, ["--version"])
    assert r.exit_code == 0 and __version__ in r.output


def test_status_json(fake_plug) -> None:  # type: ignore[no-untyped-def]
    r = runner.invoke(app, ["-H", "1.2.3.4", "-o", "json", "status"])
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)
    assert data["power_w"] == 12.5 and data["nickname"] == "Lamp" and data["device_on"] is False


def test_on_off_toggle(fake_plug) -> None:  # type: ignore[no-untyped-def]
    assert runner.invoke(app, ["-H", "h", "on"]).exit_code == 0
    assert fake_plug.device_on is True
    r = runner.invoke(app, ["-H", "h", "-o", "json", "toggle"])
    assert json.loads(r.stdout) == {"device_on": False}


def test_no_plug_selected_is_usage_error() -> None:
    r = runner.invoke(app, ["status"])
    assert r.exit_code == 2
    assert "no plug selected" in r.output


def test_unreachable_exit_code(fake_plug) -> None:  # type: ignore[no-untyped-def]
    fake_plug.unreachable = True
    r = runner.invoke(app, ["-H", "h", "status"])
    assert r.exit_code == 3


def test_reboot_requires_confirmation_without_tty(fake_plug) -> None:  # type: ignore[no-untyped-def]
    r = runner.invoke(app, ["-H", "h", "reboot"])
    assert r.exit_code == 2 and "--yes" in r.output
    assert runner.invoke(app, ["-H", "h", "reboot", "--yes"]).exit_code == 0
    assert fake_plug.calls[-1][0] == "device_reboot"


def test_timer_countdown(fake_plug) -> None:  # type: ignore[no-untyped-def]
    assert runner.invoke(app, ["-H", "h", "timer", "countdown"]).exit_code == 2
    both = ["-H", "h", "timer", "countdown", "--in", "1m", "--clear"]
    assert runner.invoke(app, both).exit_code == 2
    r = runner.invoke(app, ["-H", "h", "timer", "countdown", "--in", "1m30s", "--to", "on"])
    assert r.exit_code == 0, r.output
    assert fake_plug.calls[-1] == (
        "add_countdown_rule",
        {"enable": True, "delay": 90, "desired_states": {"on": True}},
    )


def test_set_overload_validates_against_rating(fake_plug) -> None:  # type: ignore[no-untyped-def]
    assert runner.invoke(app, ["-H", "h", "protection", "set-overload"]).exit_code == 2
    r = runner.invoke(app, ["-H", "h", "protection", "set-overload", "--watts", "9999"])
    assert r.exit_code == 2 and "rated" in r.output


def test_led_night(fake_plug) -> None:  # type: ignore[no-untyped-def]
    r = runner.invoke(app, ["-H", "h", "led", "night", "--start", "22:30", "--end", "6:00"])
    assert r.exit_code == 0, r.output
    assert fake_plug.calls[-1][1]["night_mode"] == {
        "night_mode_type": "custom",
        "start_time": 1350,
        "end_time": 360,
    }
    assert runner.invoke(app, ["-H", "h", "led", "night", "--start", "25:00"]).exit_code == 2


def test_call_rejects_bad_json(fake_plug) -> None:  # type: ignore[no-untyped-def]
    assert runner.invoke(app, ["-H", "h", "call", "x", "{nope"]).exit_code == 2
    r = runner.invoke(app, ["-H", "h", "call", "get_device_info"])
    assert r.exit_code == 0 and json.loads(r.stdout)["result"]["nickname"] == "Lamp"


def test_config_alias_flow(fake_plug) -> None:  # type: ignore[no-untyped-def]
    assert runner.invoke(app, ["config", "add-plug", "office", "10.0.0.9"]).exit_code == 0
    r = runner.invoke(app, ["-o", "json", "config", "show"])
    assert json.loads(r.stdout)["default"] == "office"
    assert runner.invoke(app, ["status"]).exit_code == 0  # default alias used
    assert runner.invoke(app, ["-p", "nope", "status"]).exit_code == 2
    assert runner.invoke(app, ["config", "remove-plug", "office"]).exit_code == 0


def test_parsers() -> None:
    assert parse_duration("90") == 90
    assert parse_duration("1h30m") == 5400
    assert parse_duration("250ms") == 0.25
    assert parse_hhmm("07:05") == 425
    with pytest.raises(typer.BadParameter):
        parse_duration("soon")
