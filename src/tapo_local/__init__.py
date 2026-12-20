"""tapo_local: cloud-free local control for TP-Link Tapo TPAP plugs (P110, P115, ...)."""

from importlib.metadata import PackageNotFoundError, version

from tapo_local.client import RetryPolicy, TapoPlug
from tapo_local.errors import (
    DeviceError,
    HandshakeError,
    MissingExtraError,
    NotConnectedError,
    TapoError,
    TransportError,
)
from tapo_local.models import EnergyInterval, EnergyUsage, LedRule, RunningInfo

try:
    __version__ = version("tapo-local")
except PackageNotFoundError:  # running from a source checkout without install
    __version__ = "0.0.0"

__all__ = [
    "DeviceError",
    "EnergyInterval",
    "EnergyUsage",
    "HandshakeError",
    "LedRule",
    "MissingExtraError",
    "NotConnectedError",
    "RetryPolicy",
    "RunningInfo",
    "TapoError",
    "TapoPlug",
    "TransportError",
    "__version__",
]
