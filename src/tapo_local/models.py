"""Typed views over the plug's JSON responses, plus small enums used by the API and CLI."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from typing import Any

MWH_PER_WH = 1000


class LedRule(StrEnum):
    ALWAYS = "always"
    NEVER = "never"
    NIGHT_MODE = "night_mode"


class EnergyInterval(IntEnum):
    """Bucket size (minutes) for ``get_energy_data``."""

    HOURLY = 60
    DAILY = 1440


@dataclass(frozen=True)
class RunningInfo:
    device_on: bool
    on_time_s: int
    rssi_dbm: int | None
    signal_level: int | None
    overheat_status: str | None
    overcurrent_status: str | None
    power_protection_status: str | None
    charging_status: str | None
    raw: dict[str, Any] = field(repr=False, compare=False)

    @classmethod
    def from_json(cls, r: dict[str, Any]) -> RunningInfo:
        return cls(
            device_on=bool(r.get("device_on")),
            on_time_s=int(r.get("on_time", 0)),
            rssi_dbm=r.get("rssi"),
            signal_level=r.get("signal_level"),
            overheat_status=r.get("overheat_status"),
            overcurrent_status=r.get("overcurrent_status"),
            power_protection_status=r.get("power_protection_status"),
            charging_status=r.get("charging_status"),
            raw=r,
        )

    @property
    def overheated(self) -> bool:
        return self.overheat_status not in (None, "normal")


@dataclass(frozen=True)
class EnergyUsage:
    today_wh: float
    month_wh: float
    today_runtime_min: int
    month_runtime_min: int
    charge: list[float]
    raw: dict[str, Any] = field(repr=False, compare=False)

    @classmethod
    def from_json(cls, e: dict[str, Any]) -> EnergyUsage:
        return cls(
            today_wh=e.get("today_energy_mwh", 0) / MWH_PER_WH,
            month_wh=e.get("month_energy_mwh", 0) / MWH_PER_WH,
            today_runtime_min=int(e.get("today_runtime", 0)),
            month_runtime_min=int(e.get("month_runtime", 0)),
            charge=list(e.get("electricity_charge") or []),
            raw=e,
        )
