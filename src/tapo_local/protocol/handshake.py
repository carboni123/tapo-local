"""The TPAP login (discover -> pake_register -> pake_share), shared by BLE and HTTP."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from tapo_local.errors import HandshakeError
from tapo_local.protocol import constants as c
from tapo_local.protocol.codec import JsonDict, b64d, b64e
from tapo_local.protocol.crypto import SessionCipher, Spake2Plus, derive_passcode

log = logging.getLogger(__name__)

# Sends {"method": "login", "params": params} and returns the response's "result" dict,
# raising HandshakeError if the device rejects it.
LoginFn = Callable[[JsonDict], Awaitable[JsonDict]]


@dataclass(frozen=True)
class Session:
    cipher: SessionCipher
    stok: str | None
    start_seq: int | None
    mac: str


async def tpap_handshake(login: LoginFn, fallback_mac: str | None = None) -> Session:
    """Run the three-message SPAKE2+ login over any transport."""
    disc = await login({"sub_method": "discover"})
    mac = disc.get("mac") or fallback_mac
    if not mac:
        raise HandshakeError("device did not report its MAC during discover")
    log.debug("discover: mac=%s", mac)
    passcode = derive_passcode(mac)

    user_random = b64e(secrets.token_bytes(c.USER_RANDOM_LEN))
    reg = await login(
        {
            "sub_method": "pake_register",
            "username": c.USERNAME,
            "user_random": user_random,
            "cipher_suites": c.REQUESTED_CIPHER_SUITES,
            "encryption": [c.ENCRYPTION],
            "passcode_type": c.PASSCODE_TYPE,
        }
    )
    suite = reg.get("cipher_suites", c.REQUESTED_CIPHER_SUITES[0])
    if suite not in c.SUPPORTED_CIPHER_SUITES:
        raise HandshakeError(f"device asked for unsupported SPAKE2+ cipher suite {suite!r}")
    encryption = reg.get("encryption") or c.ENCRYPTION
    if encryption != c.ENCRYPTION:
        raise HandshakeError(f"device asked for unsupported encryption {encryption!r}")
    if reg.get("extra_crypt"):
        raise HandshakeError("device requested compatibility (extra_crypt) mode; not supported")

    try:
        context = hashlib.sha256(
            c.SPAKE_CONTEXT_TAG + b64d(user_random) + b64d(reg["dev_random"])
        ).digest()
        salt, dev_share = b64d(reg["dev_salt"]), b64d(reg["dev_share"])
        iterations = int(reg.get("iterations", c.DEFAULT_PBKDF2_ITERATIONS))
    except (KeyError, ValueError) as e:
        raise HandshakeError(f"malformed pake_register response: {e}") from e

    def compute() -> tuple[Spake2Plus, bytes, bytes, bytes]:
        spake = Spake2Plus(passcode, salt, iterations, context)
        return spake, *spake.finish(dev_share)

    # PBKDF2 + pure-Python EC math take long enough to stall an event loop (e.g. Home
    # Assistant's), so run them in a worker thread.
    try:
        spake, user_confirm, dev_confirm, ke = await asyncio.to_thread(compute)
    except ValueError as e:
        raise HandshakeError(f"malformed pake_register response: {e}") from e

    share = await login(
        {
            "sub_method": "pake_share",
            "user_share": b64e(spake.share.encode()),
            "user_confirm": b64e(user_confirm),
        }
    )
    try:
        confirmed = secrets.compare_digest(b64d(share["dev_confirm"]), dev_confirm)
    except (KeyError, ValueError) as e:
        raise HandshakeError(f"malformed pake_share response: {e}") from e
    if not confirmed:
        raise HandshakeError("device confirmation failed (wrong passcode / MAC?)")

    start_seq = share.get("start_seq")
    log.debug("handshake complete; start_seq=%s", start_seq)
    return Session(
        cipher=SessionCipher(ke),
        stok=share.get("stok"),
        start_seq=int(start_seq) if start_seq is not None else None,
        mac=mac,
    )
