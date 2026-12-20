"""Known-answer tests captured from the pre-refactor code, plus SPAKE2+ self-consistency."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import struct

import pytest

from tapo_local.errors import DeviceError, HandshakeError
from tapo_local.protocol import crypto
from tapo_local.protocol.codec import (
    b64d,
    b64e,
    check_response,
    decode_b64_fields,
)
from tapo_local.protocol.crypto import (
    INF,
    NN,
    G,
    M,
    Point,
    SessionCipher,
    Spake2Plus,
    decode_point,
    derive_passcode,
    hkdf,
)
from tapo_local.protocol.handshake import tpap_handshake
from tapo_local.transport.ble import pack_tslp, parse_tslp


def test_derive_passcode_kat() -> None:
    expected = "F9F270978BAA582014CFC81E2B5966D92923B7F784DD84FD75429E38CC4EEFC9"
    assert derive_passcode("AA:BB:CC:DD:EE:FF") == expected
    assert derive_passcode("aa-bb-cc-dd-ee-ff") == expected


def test_derive_passcode_rejects_bad_mac() -> None:
    with pytest.raises(ValueError, match="6-byte MAC"):
        derive_passcode("AA:BB:CC")


def test_session_cipher_kat_and_roundtrip() -> None:
    c = SessionCipher(bytes(range(32)))
    ct = c.encrypt(b'{"method":"x"}', 7)
    assert ct.hex() == "85af1fe952689a2387b5adaa8072eebe8c5fca859b8cbf9877ef2d66d1fb"
    assert c.decrypt(ct, 7) == b'{"method":"x"}'


def test_tslp_kat_roundtrip_and_crc() -> None:
    pkt = pack_tslp(2, "abc", 42, b"hello")
    assert pkt.hex() == "010102000000000561626300000000000000002a6fd590d168656c6c6f"
    buf = bytearray(pkt + b"\x01\x02")  # trailing bytes of a next, incomplete packet
    assert parse_tslp(buf) == (2, "abc", 42, b"hello")
    assert buf == bytearray(b"\x01\x02")
    assert parse_tslp(buf) is None


def test_point_encoding_roundtrip() -> None:
    p = G * 12345
    assert decode_point(p.encode()) == p
    compressed = bytes([2 + (p.y or 0) % 2]) + (p.x or 0).to_bytes(32, "big")
    assert decode_point(compressed) == p
    assert G * crypto.N == INF
    assert G - G == INF


def test_spake2plus_kat(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(crypto.secrets, "randbelow", lambda n: 123456788)
    s = Spake2Plus("PASS", b"saltsaltsaltsalt", 1000, b"ctx")
    assert s.share.encode().hex() == (
        "041d403645b98f4ba3ee6af25b82e2084f14ac4de2d8b4832e37ed559d8088b8d3"
        "6fc1bb70a0bbddada75cd8b21281f47413c77db1cef7c1489d6cc0ef339fba3b"
    )
    uc, dc, ke = s.finish((G * 987654321).encode())
    assert uc.hex() == "83115e1feff630ae9ed423df1f22d41b23d61d25989e95b02d50210c8ba0dbf1"
    assert dc.hex() == "6292a777680ae4e0d7805c382f58a8a8ac2cbb070fc67be8c925d0fad7a0da42"
    assert ke.hex() == "fbe3a7560a7dda52eab5b4f93676480b7267427b59bf948be8546f41d090295f"


class FakeDevice:
    """Verifier side of SPAKE2+ (what the plug runs), for end-to-end handshake tests."""

    def __init__(self, mac: str, *, tamper: bool = False, encryption: str = "aes_128_ccm"):
        self.mac = mac
        self.tamper = tamper
        self.encryption = encryption
        self.salt = b"devsalt-12345678"
        self.iterations = 1000
        self.ke: bytes | None = None

    async def login(self, params: dict) -> dict:
        sub = params["sub_method"]
        if sub == "discover":
            return {"mac": self.mac}
        if sub == "pake_register":
            passcode = derive_passcode(self.mac)
            dk = hashlib.pbkdf2_hmac("sha256", passcode.encode(), self.salt, self.iterations, 80)
            self.w0 = int.from_bytes(dk[:40], "big") % crypto.N
            w1 = int.from_bytes(dk[40:], "big") % crypto.N
            self.L = G * w1
            self.y = 424242
            self.Y = G * self.y + NN * self.w0
            self.dev_random = b"r" * 32
            self.context = hashlib.sha256(
                b"PAKE V1" + b64d(params["user_random"]) + self.dev_random
            ).digest()
            return {
                "dev_random": b64e(self.dev_random),
                "dev_salt": b64e(self.salt),
                "dev_share": b64e(self.Y.encode()),
                "iterations": self.iterations,
                "cipher_suites": 1,
                "encryption": self.encryption,
            }
        if sub == "pake_share":
            X = decode_point(b64d(params["user_share"]))
            Z = (X - M * self.w0) * self.y
            V = self.L * self.y

            def lp(b: bytes) -> bytes:
                return struct.pack("<Q", len(b)) + b

            tt = b"".join(
                lp(p)
                for p in (
                    self.context,
                    b"",
                    b"",
                    M.encode(),
                    NN.encode(),
                    X.encode(),
                    self.Y.encode(),
                    Z.encode(),
                    V.encode(),
                    self.w0.to_bytes(32, "big"),
                )
            )
            k = hashlib.sha256(tt).digest()
            conf = hkdf(k, None, b"ConfirmationKeys", 64)
            self.ke = hkdf(k, None, b"SharedKey", 32)
            expect_user = hmac.new(conf[:32], self.Y.encode(), hashlib.sha256).digest()
            assert b64d(params["user_confirm"]) == expect_user, "client confirm mismatch"
            dev_confirm = hmac.new(conf[32:], X.encode(), hashlib.sha256).digest()
            if self.tamper:
                dev_confirm = bytes(32)
            return {"dev_confirm": b64e(dev_confirm), "stok": "TOKEN", "start_seq": 5}
        raise AssertionError(sub)


def test_handshake_end_to_end() -> None:
    dev = FakeDevice("11:22:33:44:55:66")
    session = asyncio.run(tpap_handshake(dev.login))
    assert session.stok == "TOKEN" and session.start_seq == 5
    assert dev.ke is not None
    assert SessionCipher(dev.ke).decrypt(session.cipher.encrypt(b"hi", 1), 1) == b"hi"


def test_handshake_rejects_bad_device_confirm() -> None:
    with pytest.raises(HandshakeError, match="confirmation failed"):
        asyncio.run(tpap_handshake(FakeDevice("11:22:33:44:55:66", tamper=True).login))


def test_handshake_rejects_unsupported_encryption() -> None:
    dev = FakeDevice("11:22:33:44:55:66", encryption="aes_256_gcm")
    with pytest.raises(HandshakeError, match="unsupported encryption"):
        asyncio.run(tpap_handshake(dev.login))


def test_check_response_and_b64_fields() -> None:
    assert check_response({"error_code": 0, "result": {"a": 1}}, "x") == {"a": 1}
    with pytest.raises(DeviceError) as ei:
        check_response({"error_code": -1}, "thing")
    assert ei.value.code == -1
    nick = b64e(b"Lamp")
    assert decode_b64_fields({"nickname": nick, "l": [{"ssid": "!!notb64"}]}) == {
        "nickname": "Lamp",
        "l": [{"ssid": "!!notb64"}],
    }


def test_point_equality_type_guard() -> None:
    assert (Point(1, 2) == "x") is False
