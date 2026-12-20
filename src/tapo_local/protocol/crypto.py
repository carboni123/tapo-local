"""P-256 point arithmetic, SPAKE2+ (RFC 9383) initiator, passcode derivation and the
AES-128-CCM session cipher.

``cryptography`` does not expose raw EC point addition, which SPAKE2+ needs, so the curve
math is implemented here directly. It only ever runs on the client side of a handshake.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import struct

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESCCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from tapo_local.protocol import constants as c

P, A, B, N = c.P256_P, c.P256_A, c.P256_B, c.P256_N


def hkdf(ikm: bytes, salt: bytes | None, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


class Point:
    """Affine point on P-256. ``Point(None, None)`` is the point at infinity."""

    __slots__ = ("x", "y")

    def __init__(self, x: int | None, y: int | None) -> None:
        self.x, self.y = x, y

    def is_inf(self) -> bool:
        return self.x is None

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Point):
            return NotImplemented
        return self.x == other.x and self.y == other.y

    def __hash__(self) -> int:
        return hash((self.x, self.y))

    def __repr__(self) -> str:
        return "Point(inf)" if self.is_inf() else f"Point({self.x:#x}, {self.y:#x})"

    def __add__(self, q: Point) -> Point:
        if self.x is None or self.y is None:
            return q
        if q.x is None or q.y is None:
            return self
        if self.x == q.x and (self.y + q.y) % P == 0:
            return INF
        if self == q:
            m = (3 * self.x * self.x + A) * pow(2 * self.y, -1, P) % P
        else:
            m = (q.y - self.y) * pow(q.x - self.x, -1, P) % P
        x = (m * m - self.x - q.x) % P
        y = (m * (self.x - x) - self.y) % P
        return Point(x, y)

    def __neg__(self) -> Point:
        if self.x is None or self.y is None:
            return self
        return Point(self.x, (-self.y) % P)

    def __sub__(self, q: Point) -> Point:
        return self + (-q)

    def __mul__(self, k: int) -> Point:
        k %= N
        result, base = INF, self
        while k:
            if k & 1:
                result = result + base
            base = base + base
            k >>= 1
        return result

    __rmul__ = __mul__

    def encode(self) -> bytes:
        """Uncompressed SEC1 encoding (0x04 || X || Y)."""
        if self.x is None or self.y is None:
            raise ValueError("cannot encode the point at infinity")
        return b"\x04" + self.x.to_bytes(32, "big") + self.y.to_bytes(32, "big")


INF = Point(None, None)
G = Point(c.P256_GX, c.P256_GY)


def decode_point(data: bytes) -> Point:
    """Decode an uncompressed (0x04) or compressed (0x02/0x03) SEC1 point."""
    if not data:
        raise ValueError("empty point encoding")
    if data[0] == 0x04 and len(data) == 65:
        return Point(int.from_bytes(data[1:33], "big"), int.from_bytes(data[33:65], "big"))
    if data[0] in (0x02, 0x03) and len(data) == 33:
        x = int.from_bytes(data[1:33], "big")
        y = pow((x * x * x + A * x + B) % P, (P + 1) // 4, P)
        if (y & 1) != (data[0] & 1):
            y = (-y) % P
        return Point(x, y)
    raise ValueError("bad point encoding")


M = decode_point(c.SPAKE_M)
NN = decode_point(c.SPAKE_N)


def derive_passcode(mac: str) -> str:
    """Derive the plug's default setup passcode from its MAC address (any separator)."""
    raw = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    if len(raw) != 6:
        raise ValueError(f"expected a 6-byte MAC, got {mac!r}")
    ikm = c.PASSCODE_APP_SECRET + raw[3:6] + raw[0:3]
    return hkdf(ikm, c.PASSCODE_SALT, c.PASSCODE_INFO, 32).hex().upper()


def _length_prefixed(b: bytes) -> bytes:
    return struct.pack("<Q", len(b)) + b


class Spake2Plus:
    """SPAKE2+ initiator (the app / "user" side)."""

    def __init__(self, passcode: str, salt: bytes, iterations: int, context: bytes) -> None:
        self.context = context
        dk = hashlib.pbkdf2_hmac("sha256", passcode.encode(), salt, iterations, c.PBKDF2_OUTPUT_LEN)
        self.w0 = int.from_bytes(dk[:40], "big") % N
        self.w1 = int.from_bytes(dk[40:80], "big") % N
        self.x = secrets.randbelow(N - 1) + 1  # random scalar in [1, N-1]
        self.share = G * self.x + M * self.w0  # X, sent to the device

    def finish(self, dev_share: bytes) -> tuple[bytes, bytes, bytes]:
        """Consume the device share Y; return (user_confirm, expected_dev_confirm, Ke)."""
        y_point = decode_point(dev_share)
        yn = y_point - NN * self.w0
        z = yn * self.x
        v = yn * self.w1
        transcript = b"".join(
            _length_prefixed(part)
            for part in (
                self.context,
                b"",
                b"",
                M.encode(),
                NN.encode(),
                self.share.encode(),
                y_point.encode(),
                z.encode(),
                v.encode(),
                self.w0.to_bytes(32, "big"),
            )
        )
        k_main = hashlib.sha256(transcript).digest()
        conf = hkdf(k_main, None, b"ConfirmationKeys", 64)
        kca, kcb = conf[:32], conf[32:]
        ke = hkdf(k_main, None, b"SharedKey", 32)
        user_confirm = hmac.new(kca, y_point.encode(), hashlib.sha256).digest()
        dev_confirm = hmac.new(kcb, self.share.encode(), hashlib.sha256).digest()
        return user_confirm, dev_confirm, ke


class SessionCipher:
    """AES-128-CCM session keyed from the SPAKE2+ shared secret Ke."""

    def __init__(self, ke: bytes) -> None:
        key = hkdf(ke, c.AES_KEY_SALT, c.AES_KEY_INFO, 32)[:16]
        self._nonce_base = hkdf(ke, c.AES_IV_SALT, c.AES_IV_INFO, 32)[:12]
        self._ccm = AESCCM(key, tag_length=c.AES_TAG_LEN)

    def _nonce(self, seq: int) -> bytes:
        return self._nonce_base[:8] + struct.pack(">I", seq & 0xFFFFFFFF)

    def encrypt(self, plain: bytes, seq: int) -> bytes:
        return self._ccm.encrypt(self._nonce(seq), plain, None)

    def decrypt(self, blob: bytes, seq: int) -> bytes:
        return self._ccm.decrypt(self._nonce(seq), blob, None)
