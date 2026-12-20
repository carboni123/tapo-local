"""Exception hierarchy. Everything the library raises derives from :class:`TapoError`."""

from __future__ import annotations

from typing import Any


class TapoError(Exception):
    """Base class for every error raised by tapo_local."""


class TransportError(TapoError):
    """The plug could not be reached, or the connection broke mid-request."""


class HandshakeError(TapoError):
    """The TPAP / SPAKE2+ login was rejected or used unsupported parameters."""


class NotConnectedError(TapoError):
    """A command was sent before a secure session existed."""


class DeviceError(TapoError):
    """The plug answered, but with a non-zero ``error_code``."""

    def __init__(self, what: str, code: int, response: dict[str, Any]) -> None:
        super().__init__(f"{what} failed with error_code {code}")
        self.what = what
        self.code = code
        self.response = response


class MissingExtraError(TapoError):
    """An optional dependency (extra) is required for this feature."""

    def __init__(self, extra: str, module: str) -> None:
        super().__init__(
            f"this feature needs the optional {module!r} package: "
            f"install it with  pip install 'tapo-local[{extra}]'"
        )
        self.extra = extra
