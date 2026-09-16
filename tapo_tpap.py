"""Provision a Bluetooth-only TP-Link Tapo plug (protocol "TPAP", advertisement byte 0x04)
onto Wi-Fi without the Tapo app or cloud.

Reverse-engineered from the Tapo Android app 3.20.754 (packages g01/hk1/mj1/nj1/gk1/
com.tplink.tls.* / com.tplink.security.*). The handshake is SPAKE2+ (RFC 9383, P-256,
SHA-256), authenticated by a passcode derived from the device's MAC plus a fixed app
secret. After the handshake, JSON commands are carried in AES-128-CCM inside TP-Link's
"TSLP" framing.

  GATT       service 0x8641, write 0x8883, poll-read 0x8882
  framing    24-byte TSLP header (CRC32) + body; type 1 = auth JSON, type 2 = business
  handshake  discover -> pake_register -> pake_share  (login/TslpAuthRequest)
  passcode   HKDF-SHA256("GqY5o136oa4i6VprTlMW2DpVXxmfW8" + mac[3:6] + mac[0:3],
                          salt="tp-kdf-salt-default-passcode", info="tp-kdf-info-default-passcode")
             hex-uppercased  ->  PBKDF2-SHA256 -> SPAKE2+ w0/w1
  session    Ke -> HKDF-SHA256 -> AES-128-CCM key + nonce base; nonce = base[:8] || BE32(seq)

Usage:
  python tapo_tpap.py info
  python tapo_tpap.py scan
  python tapo_tpap.py join "SSID"          # password via prompt or $TAPO_WIFI_PASSWORD
  python tapo_tpap.py call get_device_info
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import getpass
import hashlib
import hmac
import json
import os
import secrets
import struct
import sys
import time
import uuid
import zlib

from bleak import BleakClient, BleakScanner
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESCCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

SERVICE_UUID = "00008641-0000-1000-8000-00805f9b34fb"
READ_UUID = "00008882-0000-1000-8000-00805f9b34fb"
WRITE_UUID = "00008883-0000-1000-8000-00805f9b34fb"

APP_MAX_MTU = 255
TSLP_HEADER_LEN = 24
CRC_MAGIC = -1832963859  # gk1.a checksum placeholder before CRC32 is written back

# jk1.a.b — passcode derivation
PASSCODE_APP_SECRET = b"GqY5o136oa4i6VprTlMW2DpVXxmfW8"   # 30 bytes, baked into the app
PASSCODE_SALT = b"tp-kdf-salt-default-passcode"
PASSCODE_INFO = b"tp-kdf-info-default-passcode"

USERNAME = hashlib.md5(b"admin").hexdigest()   # ib1.a.h("admin")
SPAKE_CONTEXT_TAG = b"PAKE V1"                  # Spake2pBean.SPAKE2P_CONTEXT_TAG

VERBOSE = False


def log(*a):
    if VERBOSE:
        print("[debug]", *a, file=sys.stderr)


def b64e(b: bytes) -> str:
    return base64.b64encode(b).decode()


def b64d(s: str) -> bytes:
    return base64.b64decode(s)


def hkdf(ikm: bytes, salt: bytes | None, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


# --------------------------------------------------------------------------
# P-256 affine point math (only what SPAKE2+ needs)
# --------------------------------------------------------------------------

P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
A = P - 3
B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5


class Point:
    __slots__ = ("x", "y")

    def __init__(self, x, y):  # (None, None) is the point at infinity
        self.x, self.y = x, y

    def is_inf(self) -> bool:
        return self.x is None

    def __eq__(self, o) -> bool:
        return self.x == o.x and self.y == o.y

    def __add__(self, q: "Point") -> "Point":
        if self.is_inf():
            return q
        if q.is_inf():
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

    def __neg__(self) -> "Point":
        return self if self.is_inf() else Point(self.x, (-self.y) % P)

    def __sub__(self, q: "Point") -> "Point":
        return self + (-q)

    def __mul__(self, k: int) -> "Point":
        k %= N
        r, base = INF, self
        while k:
            if k & 1:
                r = r + base
            base = base + base
            k >>= 1
        return r

    __rmul__ = __mul__

    def encode(self) -> bytes:
        return b"\x04" + self.x.to_bytes(32, "big") + self.y.to_bytes(32, "big")


INF = Point(None, None)
G = Point(GX, GY)


def decode_point(data: bytes) -> Point:
    if data[0] == 0x04:
        return Point(int.from_bytes(data[1:33], "big"), int.from_bytes(data[33:65], "big"))
    if data[0] in (0x02, 0x03):
        x = int.from_bytes(data[1:33], "big")
        y = pow((x * x * x + A * x + B) % P, (P + 1) // 4, P)
        if (y & 1) != (data[0] & 1):
            y = (-y) % P
        return Point(x, y)
    raise ValueError("bad point encoding")


# Standard RFC 9383 SPAKE2+ seed points for P-256 (from nj1.d)
M = decode_point(bytes.fromhex("02886e2f97ace46e55ba9dd7242579f2993b64e16ef3dcab95afd497333d8fa12f"))
Nn = decode_point(bytes.fromhex("03d8bbd6c639c62937b04d997f38c3770719c629d7014d49a24b4f98baa1292b49"))


# --------------------------------------------------------------------------
# passcode + SPAKE2+
# --------------------------------------------------------------------------

def derive_passcode(mac: str) -> str:
    raw = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    if len(raw) != 6:
        raise ValueError(f"expected a 6-byte MAC, got {mac!r}")
    ikm = PASSCODE_APP_SECRET + raw[3:6] + raw[0:3]
    return hkdf(ikm, PASSCODE_SALT, PASSCODE_INFO, 32).hex().upper()


class Spake2Plus:
    """SPAKE2+ initiator (the "user"/app side), matching mj1.* exactly."""

    def __init__(self, passcode: str, salt: bytes, iterations: int, context: bytes):
        self.context = context
        dk = hashlib.pbkdf2_hmac("sha256", passcode.encode(), salt, iterations, 80)
        self.w0 = int.from_bytes(dk[:40], "big") % N
        self.w1 = int.from_bytes(dk[40:80], "big") % N
        self.x = secrets.randbelow(N - 1) + 1          # random in [1, N-1]
        self.X = G * self.x + M * self.w0              # our share

    def finish(self, dev_share: bytes) -> tuple[bytes, bytes, bytes]:
        """Consume the device share Y; return (user_confirm, expected_dev_confirm, Ke)."""
        Y = decode_point(dev_share)
        YN = Y - Nn * self.w0
        Z = YN * self.x
        V = YN * self.w1

        def lp(b: bytes) -> bytes:                      # 8-byte little-endian length prefix
            return struct.pack("<Q", len(b)) + b

        w0b = self.w0.to_bytes(32, "big")
        tt = b"".join(lp(p) for p in (
            self.context, b"", b"",
            M.encode(), Nn.encode(), self.X.encode(), Y.encode(), Z.encode(), V.encode(), w0b,
        ))
        k_main = hashlib.sha256(tt).digest()
        conf = hkdf(k_main, None, b"ConfirmationKeys", 64)
        kca, kcb = conf[:32], conf[32:]
        ke = hkdf(k_main, None, b"SharedKey", 32)
        user_confirm = hmac.new(kca, Y.encode(), hashlib.sha256).digest()
        dev_confirm = hmac.new(kcb, self.X.encode(), hashlib.sha256).digest()
        return user_confirm, dev_confirm, ke


class SessionCipher:
    """AES-128-CCM session, keyed off the SPAKE2+ shared secret (SecSessionCipher/SecEncryptor)."""

    def __init__(self, ke: bytes):
        self.key = hkdf(ke, b"tp-kdf-salt-aes128-key", b"tp-kdf-info-aes128-key", 32)[:16]
        self.nonce_base = hkdf(ke, b"tp-kdf-salt-aes128-iv", b"tp-kdf-info-aes128-iv", 32)[:12]
        self.ccm = AESCCM(self.key, tag_length=16)

    def _nonce(self, seq: int) -> bytes:
        return self.nonce_base[:8] + struct.pack(">I", seq & 0xFFFFFFFF)

    def encrypt(self, plain: bytes, seq: int) -> bytes:
        return self.ccm.encrypt(self._nonce(seq), plain, None)

    def decrypt(self, blob: bytes, seq: int) -> bytes:
        return self.ccm.decrypt(self._nonce(seq), blob, None)


# --------------------------------------------------------------------------
# TSLP packet framing (gk1.a)
# --------------------------------------------------------------------------

def pack_tslp(ptype: int, tag: str, seq: int, body: bytes, second: bool = False) -> bytes:
    tag_bytes = tag.encode()[:8].ljust(8, b"\x00")
    hdr = bytearray(TSLP_HEADER_LEN)
    hdr[0] = 1
    hdr[1] = 2 if second else 1
    hdr[2] = ptype                       # 1 = auth, 2 = business
    hdr[3] = 0
    struct.pack_into(">i", hdr, 4, len(body))
    hdr[8:16] = tag_bytes
    struct.pack_into(">i", hdr, 16, seq)
    struct.pack_into(">i", hdr, 20, CRC_MAGIC)
    packet = bytes(hdr) + body
    crc = zlib.crc32(packet) & 0xFFFFFFFF
    return packet[:20] + struct.pack(">I", crc) + packet[24:]


def parse_tslp(buf: bytearray):
    """Pop one full packet as (ptype, tag, seq, body), or None if incomplete."""
    if len(buf) < TSLP_HEADER_LEN:
        return None
    body_len = struct.unpack_from(">i", buf, 4)[0]
    if body_len < 0 or len(buf) < TSLP_HEADER_LEN + body_len:
        return None
    ptype = buf[2]
    tag = bytes(buf[8:16]).rstrip(b"\x00").decode("latin1")
    seq = struct.unpack_from(">i", buf, 16)[0]
    body = bytes(buf[TSLP_HEADER_LEN:TSLP_HEADER_LEN + body_len])
    del buf[:TSLP_HEADER_LEN + body_len]
    return ptype, tag, seq, body


class GattLink:
    def __init__(self, client: BleakClient):
        self.client = client
        self.buf = bytearray()
        self.chunk = min(client.mtu_size, APP_MAX_MTU) - 5

    async def write_packet(self, packet: bytes) -> None:
        for i in range(0, len(packet), self.chunk):
            await self.client.write_gatt_char(WRITE_UUID, packet[i:i + self.chunk], response=True)

    async def read_packet(self, timeout: float = 25.0):
        deadline = time.monotonic() + timeout
        while True:
            frame = parse_tslp(self.buf)
            if frame is not None:
                return frame
            if time.monotonic() > deadline:
                raise TimeoutError("no TSLP packet from device")
            data = bytes(await self.client.read_gatt_char(READ_UUID))
            if data:
                self.buf += data
            else:
                await asyncio.sleep(0.05)


# --------------------------------------------------------------------------
# TPAP client: handshake + business calls
# --------------------------------------------------------------------------

class TapoTpap:
    def __init__(self, link: GattLink, ble_mac: str):
        self.link = link
        self.ble_mac = ble_mac
        self.cipher: SessionCipher | None = None
        self.session_id = "RAW"
        self.start_seq: int | None = None
        self.seq_counter = 0

    async def _auth(self, params: dict, second: bool = False) -> dict:
        seq = secrets.randbelow(0x7FFFFFFF)
        body = json.dumps({"method": "login", "params": params}, separators=(",", ":")).encode()
        log(">> auth", body.decode())
        await self.link.write_packet(pack_tslp(1, "", seq, body, second))
        while True:
            ptype, _tag, _seq, rbody = await self.link.read_packet()
            if ptype == 1:
                resp = json.loads(rbody.decode())
                log("<< auth", json.dumps(resp)[:400])
                err = resp.get("error_code", resp.get("err_code", 0))
                if err != 0:
                    raise RuntimeError(f"handshake rejected: {resp}")
                return resp.get("result") or {}
            log("ignoring non-auth packet type", ptype)

    async def handshake(self) -> None:
        # 1. discover
        disc = await self._auth({"sub_method": "discover"})
        mac = disc.get("mac") or self.ble_mac
        pake = disc.get("pake") or (disc.get("tpap") or {}).get("pake") or []
        log("device mac", mac, "pake", pake)
        passcode = derive_passcode(mac)

        # 2. pake_register
        user_random = b64e(secrets.token_bytes(32))
        reg = await self._auth({
            "sub_method": "pake_register",
            "username": USERNAME,
            "user_random": user_random,
            "cipher_suites": [1],
            "encryption": ["aes_128_ccm"],
            "passcode_type": "default_userpw",
        })
        suite = reg.get("cipher_suites", 1)
        if suite not in (1, 3, 6):
            raise RuntimeError(f"device asked for unsupported SPAKE2+ cipher suite {suite}")
        if (reg.get("encryption") or "aes_128_ccm") != "aes_128_ccm":
            raise RuntimeError(f"device asked for unsupported encryption {reg.get('encryption')}")
        if reg.get("extra_crypt"):
            raise RuntimeError("device requested compatibility (extra_crypt) mode; not supported")

        context = hashlib.sha256(SPAKE_CONTEXT_TAG + b64d(user_random) + b64d(reg["dev_random"])).digest()
        spake = Spake2Plus(passcode, b64d(reg["dev_salt"]), reg.get("iterations", 10000), context)
        user_confirm, dev_confirm, ke = spake.finish(b64d(reg["dev_share"]))

        # 3. pake_share
        share = await self._auth({
            "sub_method": "pake_share",
            "user_share": b64e(spake.X.encode()),
            "user_confirm": b64e(user_confirm),
        })
        if b64d(share["dev_confirm"]) != dev_confirm:
            raise RuntimeError("device confirmation failed (wrong passcode / MAC?)")

        self.cipher = SessionCipher(ke)
        self.session_id = share.get("stok") or "RAW"
        self.start_seq = share.get("start_seq")
        if self.start_seq is not None:
            self.seq_counter = self.start_seq
        log("handshake complete; session", self.session_id, "start_seq", self.start_seq)

    async def call(self, method: str, params=None, timeout: float = 30.0) -> dict:
        assert self.cipher is not None
        if self.start_seq is not None:
            self.seq_counter += 1
            seq = self.seq_counter & 0x7FFFFFFF
        else:
            seq = secrets.randbelow(0x7FFFFFFF)
        req = {"method": method, "requestTimeMils": int(time.time() * 1000), "terminalUUID": str(uuid.uuid4())}
        if params is not None:
            req["params"] = params
        plain = json.dumps(req, separators=(",", ":")).encode()
        log(">> call", plain.decode()[:300])
        await self.link.write_packet(pack_tslp(2, self.session_id, seq, self.cipher.encrypt(plain, seq)))
        while True:
            ptype, _tag, rseq, rbody = await self.link.read_packet(timeout)
            if ptype != 2:
                log("ignoring non-business packet type", ptype)
                continue
            resp = json.loads(self.cipher.decrypt(rbody, rseq).decode())
            log("<< call", json.dumps(resp)[:300])
            return resp


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def check(resp: dict, what: str) -> dict:
    if resp.get("error_code", 0) != 0:
        raise RuntimeError(f"{what} failed: {resp}")
    return resp.get("result") or {}


def decode_b64_fields(obj, keys=("ssid", "nickname")):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in keys and isinstance(v, str):
                try:
                    v = b64d(v).decode()
                except Exception:
                    pass
            out[k] = decode_b64_fields(v, keys)
        return out
    if isinstance(obj, list):
        return [decode_b64_fields(x, keys) for x in obj]
    return obj


async def scan_networks(dev: TapoTpap) -> list[dict]:
    nets, start = [], 0
    while True:
        res = check(await dev.call("get_wireless_scan_info",
                                   {"start_index": start, "refresh": 1 if start == 0 else 0}, timeout=45),
                    "scan")
        page = res.get("ap_list") or []
        nets += decode_b64_fields(page)
        start += len(page)
        if not page or start >= res.get("sum", start):
            return nets


async def find_device(name: str | None, address: str | None):
    def match(d, adv):
        if address:
            return d.address.lower() == address.lower()
        nm = adv.local_name or d.name or ""
        return nm.startswith(name) if name else (SERVICE_UUID in [u.lower() for u in adv.service_uuids])

    print("Looking for the device over Bluetooth...")
    d = await BleakScanner.find_device_by_filter(match, timeout=20)
    if not d:
        raise SystemExit("Device not found. Is it in setup mode and near this PC?")
    print(f"Found {d.name} ({d.address})")
    return d


async def run(args) -> None:
    device = await find_device(args.name, args.address)
    async with BleakClient(device, winrt={"use_cached_services": False}) as client:
        link = GattLink(client)
        log(f"MTU {client.mtu_size}, write chunk {link.chunk}")
        dev = TapoTpap(link, device.address)
        await dev.handshake()
        print("Secure session established.")

        if args.command == "info":
            print(json.dumps(decode_b64_fields(check(await dev.call("get_device_info"), "get_device_info")), indent=2))

        elif args.command == "scan":
            for net in sorted(await scan_networks(dev), key=lambda n: -n.get("signal_level", 0)):
                print(f"{net.get('ssid', '?'):32} signal={net.get('signal_level')} "
                      f"key_type={net.get('key_type')} channel={net.get('channel')} bssid={net.get('bssid')}")

        elif args.command == "call":
            params = json.loads(args.params) if args.params else None
            print(json.dumps(decode_b64_fields(await dev.call(args.method, params)), indent=2))

        elif args.command == "join":
            pw = os.environ.get("TAPO_WIFI_PASSWORD") or getpass.getpass(f"Wi-Fi password for {args.ssid!r}: ")
            key_type = args.key_type
            if key_type is None:
                seen = [n for n in await scan_networks(dev) if n.get("ssid") == args.ssid]
                if not seen:
                    raise SystemExit(f"The device can't see {args.ssid!r} (2.4 GHz only).")
                key_type = seen[0]["key_type"]
                print(f"Using key_type {key_type!r} from the device scan.")
            params = {"ssid": b64e(args.ssid.encode()), "password": b64e(pw.encode()), "key_type": key_type}
            check(await dev.call("set_wifi_info", params, timeout=45), "set_wifi_info")
            print("Wi-Fi credentials accepted; waiting for the device to connect...")
            for _ in range(30):
                await asyncio.sleep(3)
                try:
                    st = check(await dev.call("get_wifi_conn_status"), "get_wifi_conn_status")
                except (RuntimeError, TimeoutError, OSError) as e:
                    print(f"  status unavailable ({e}); the device may have left setup mode")
                    return
                print(f"  {decode_b64_fields(st)}")
                if st.get("status") not in (None, "", "connecting", "doing", "wait", "scanning"):
                    return


def main() -> None:
    global VERBOSE
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", default="P110_", help="BLE name prefix (default: P110_)")
    p.add_argument("--address", help="BLE MAC, overrides --name")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("info")
    sub.add_parser("scan")
    c = sub.add_parser("call")
    c.add_argument("method")
    c.add_argument("params", nargs="?")
    j = sub.add_parser("join")
    j.add_argument("ssid")
    j.add_argument("--key-type", help="e.g. wpa2_psk (default: from the device scan)")
    args = p.parse_args()
    VERBOSE = args.verbose
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
