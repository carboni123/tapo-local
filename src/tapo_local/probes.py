"""Async liveness probes (TCP connect, ICMP ping, "is the internet up?").

The blocking socket / subprocess work runs in a thread so probes never stall the event loop.
"""

from __future__ import annotations

import asyncio
import socket
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass

PING_EXTRA_GRACE_S = 2.0


@dataclass(frozen=True)
class Endpoint:
    host: str
    port: int

    @classmethod
    def parse(cls, value: str) -> Endpoint:
        """Parse ``host:port`` (IPv6 as ``[addr]:port``)."""
        host, sep, port = value.rpartition(":")
        if not sep or not host or not port.isdigit():
            raise ValueError(f"expected HOST:PORT, got {value!r}")
        return cls(host.strip("[]"), int(port))

    def __str__(self) -> str:
        return f"[{self.host}]:{self.port}" if ":" in self.host else f"{self.host}:{self.port}"


# Stable, anycast, always-on endpoints for the "is the internet still there?" check.
DEFAULT_INTERNET_PROBES: tuple[Endpoint, ...] = (
    Endpoint("1.1.1.1", 443),
    Endpoint("8.8.8.8", 53),
    Endpoint("9.9.9.9", 443),
)


def _tcp_alive_sync(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (ConnectionRefusedError, ConnectionResetError):
        return True  # something answered -> the host is powered and on the network
    except OSError:
        return False


def _ping_argv(host: str, timeout: float, platform: str = sys.platform) -> list[str]:
    if platform.startswith("win"):
        return ["ping", "-n", "1", "-w", str(int(timeout * 1000)), host]
    if platform == "darwin":  # macOS -W is in milliseconds
        return ["ping", "-c", "1", "-W", str(int(timeout * 1000)), host]
    return ["ping", "-c", "1", "-W", str(max(1, int(timeout))), host]


def _icmp_alive_sync(host: str, timeout: float) -> bool:
    try:
        r = subprocess.run(
            _ping_argv(host, timeout),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout + PING_EXTRA_GRACE_S,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return False
    return r.returncode == 0


async def tcp_alive(host: str, port: int, timeout: float) -> bool:
    """True if a TCP connection completes or is actively refused (= host is up)."""
    return await asyncio.to_thread(_tcp_alive_sync, host, port, timeout)


async def icmp_alive(host: str, timeout: float) -> bool:
    """One system ping."""
    return await asyncio.to_thread(_icmp_alive_sync, host, timeout)


async def host_alive(host: str, port: int | None, timeout: float) -> bool:
    """TCP probe if ``port`` is set (falling back to ICMP), otherwise ICMP only."""
    if port and await tcp_alive(host, port, timeout):
        return True
    return await icmp_alive(host, timeout)


async def internet_alive(
    timeout: float, probes: Sequence[Endpoint] = DEFAULT_INTERNET_PROBES
) -> bool:
    """True if any probe endpoint accepts a TCP connection."""
    results = await asyncio.gather(*(tcp_alive(p.host, p.port, timeout) for p in probes))
    return any(results)
