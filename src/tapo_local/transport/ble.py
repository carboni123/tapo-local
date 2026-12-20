"""TPAP over Bluetooth LE: the setup / provisioning channel.

Framing is TP-Link's 24-byte "TSLP" header (with CRC32) + body; type 1 carries auth JSON,
type 2 carries encrypted business JSON. ``bleak`` is an optional dependency (extra ``ble``)
and is only imported when a BLE function is actually used.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import struct
import time
import zlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from tapo_local.errors import HandshakeError, MissingExtraError, NotConnectedError
from tapo_local.protocol import constants as c
from tapo_local.protocol.codec import JsonDict, encode_request, error_code
from tapo_local.protocol.handshake import Session, tpap_handshake

if TYPE_CHECKING:
    from bleak import BleakClient

log = logging.getLogger(__name__)

DEFAULT_NAME_PREFIX = "P110_"
LOG_TRUNCATE = 400
_SEQ_MASK = 0x7FFFFFFF


@dataclass(frozen=True)
class BleConfig:
    name_prefix: str = DEFAULT_NAME_PREFIX
    scan_timeout: float = 20.0
    read_timeout: float = 25.0
    call_timeout: float = 30.0
    slow_call_timeout: float = 45.0  # Wi-Fi scan / set_wifi_info take longer
    poll_interval: float = 0.05


@dataclass(frozen=True)
class FoundPlug:
    name: str
    address: str
    rssi: int | None
    device: Any  # bleak BLEDevice


# --------------------------------------------------------------------------------------
# TSLP framing (pure; unit-tested without bleak)
# --------------------------------------------------------------------------------------


def pack_tslp(ptype: int, tag: str, seq: int, body: bytes, second: bool = False) -> bytes:
    hdr = bytearray(c.TSLP_HEADER_LEN)
    hdr[0] = 1
    hdr[1] = 2 if second else 1
    hdr[2] = ptype
    struct.pack_into(">i", hdr, 4, len(body))
    hdr[8:16] = tag.encode()[:8].ljust(8, b"\x00")
    struct.pack_into(">i", hdr, 16, seq)
    struct.pack_into(">i", hdr, 20, c.TSLP_CRC_PLACEHOLDER)
    packet = bytes(hdr) + body
    crc = zlib.crc32(packet) & 0xFFFFFFFF
    return packet[:20] + struct.pack(">I", crc) + packet[24:]


def parse_tslp(buf: bytearray) -> tuple[int, str, int, bytes] | None:
    """Pop one complete packet from ``buf`` as (ptype, tag, seq, body), or None."""
    if len(buf) < c.TSLP_HEADER_LEN:
        return None
    (body_len,) = struct.unpack_from(">i", buf, 4)
    if body_len < 0 or len(buf) < c.TSLP_HEADER_LEN + body_len:
        return None
    ptype = buf[2]
    tag = bytes(buf[8:16]).rstrip(b"\x00").decode("latin1")
    (seq,) = struct.unpack_from(">i", buf, 16)
    body = bytes(buf[c.TSLP_HEADER_LEN : c.TSLP_HEADER_LEN + body_len])
    del buf[: c.TSLP_HEADER_LEN + body_len]
    return ptype, tag, seq, body


# --------------------------------------------------------------------------------------
# bleak-backed pieces
# --------------------------------------------------------------------------------------


def _bleak() -> Any:
    try:
        import bleak
    except ImportError as e:
        raise MissingExtraError("ble", "bleak") from e
    return bleak


def is_tapo_advertisement(name: str, service_uuids: list[str], prefix: str | None) -> bool:
    if prefix and name.startswith(prefix):
        return True
    return c.BLE_SERVICE_UUID in (u.lower() for u in service_uuids)


async def discover_plugs(cfg: BleConfig) -> list[FoundPlug]:
    """Scan for every plug in setup mode, strongest signal first."""
    bleak = _bleak()
    found = await bleak.BleakScanner.discover(timeout=cfg.scan_timeout, return_adv=True)
    plugs = []
    for device, adv in found.values():
        name = adv.local_name or device.name or ""
        if is_tapo_advertisement(name, list(adv.service_uuids), cfg.name_prefix):
            plugs.append(FoundPlug(name or "?", device.address, adv.rssi, device))
    return sorted(plugs, key=lambda p: -(p.rssi if p.rssi is not None else -999))


class GattLink:
    def __init__(self, client: BleakClient, cfg: BleConfig) -> None:
        self.client = client
        self.cfg = cfg
        self.buf = bytearray()
        self.chunk = min(client.mtu_size, c.BLE_APP_MAX_MTU) - c.BLE_ATT_OVERHEAD

    async def write_packet(self, packet: bytes) -> None:
        for i in range(0, len(packet), self.chunk):
            await self.client.write_gatt_char(
                c.BLE_WRITE_UUID, packet[i : i + self.chunk], response=True
            )

    async def read_packet(self, timeout: float | None = None) -> tuple[int, str, int, bytes]:
        deadline = time.monotonic() + (timeout or self.cfg.read_timeout)
        while True:
            frame = parse_tslp(self.buf)
            if frame is not None:
                return frame
            if time.monotonic() > deadline:
                raise TimeoutError("no TSLP packet from device")
            data = bytes(await self.client.read_gatt_char(c.BLE_READ_UUID))
            if data:
                self.buf += data
            else:
                await asyncio.sleep(self.cfg.poll_interval)


class BleTransport:
    def __init__(self, link: GattLink, ble_mac: str) -> None:
        self.link = link
        self.ble_mac = ble_mac
        self._session: Session | None = None
        self._seq = 0

    @property
    def mac(self) -> str:
        """The plug's MAC as reported during the handshake (falls back to the BLE address)."""
        return self._session.mac if self._session is not None else self.ble_mac

    async def _auth(self, params: JsonDict) -> JsonDict:
        seq = secrets.randbelow(_SEQ_MASK)
        body = json.dumps({"method": "login", "params": params}, separators=(",", ":")).encode()
        log.debug(">> auth %s", params.get("sub_method"))
        await self.link.write_packet(pack_tslp(c.TSLP_TYPE_AUTH, "", seq, body))
        while True:
            ptype, _tag, _seq, rbody = await self.link.read_packet()
            if ptype != c.TSLP_TYPE_AUTH:
                log.debug("ignoring non-auth packet type %s", ptype)
                continue
            resp: JsonDict = json.loads(rbody)
            log.debug("<< auth %s", json.dumps(resp)[:LOG_TRUNCATE])
            if error_code(resp) != 0:
                raise HandshakeError(f"handshake rejected: {resp}")
            result = resp.get("result")
            return result if isinstance(result, dict) else {}

    async def handshake(self) -> None:
        self._session = await tpap_handshake(self._auth, fallback_mac=self.ble_mac)
        self._seq = self._session.start_seq or 0

    async def call(
        self, method: str, params: JsonDict | None = None, timeout: float | None = None
    ) -> JsonDict:
        if self._session is None:
            raise NotConnectedError("call() before handshake()")
        if self._session.start_seq is not None:
            self._seq += 1
            seq = self._seq & _SEQ_MASK
        else:
            seq = secrets.randbelow(_SEQ_MASK)
        plain = encode_request(method, params)
        log.debug(">> call %s", plain[:LOG_TRUNCATE].decode(errors="replace"))
        tag = self._session.stok or "RAW"
        packet = pack_tslp(c.TSLP_TYPE_BUSINESS, tag, seq, self._session.cipher.encrypt(plain, seq))
        await self.link.write_packet(packet)
        while True:
            ptype, _tag, rseq, rbody = await self.link.read_packet(
                timeout or self.link.cfg.call_timeout
            )
            if ptype != c.TSLP_TYPE_BUSINESS:
                log.debug("ignoring non-business packet type %s", ptype)
                continue
            resp: JsonDict = json.loads(self._session.cipher.decrypt(rbody, rseq))
            log.debug("<< call %s", json.dumps(resp)[:LOG_TRUNCATE])
            return resp


class BleSession:
    """``async with BleSession(plug, cfg) as dev:`` connects, handshakes, and disconnects."""

    def __init__(self, plug: FoundPlug, cfg: BleConfig) -> None:
        self.plug = plug
        self.cfg = cfg
        self._client: Any = None

    async def __aenter__(self) -> BleTransport:
        bleak = _bleak()
        self._client = bleak.BleakClient(self.plug.device, winrt={"use_cached_services": False})
        await self._client.__aenter__()
        link = GattLink(self._client, self.cfg)
        log.debug("MTU %s, write chunk %s", self._client.mtu_size, link.chunk)
        dev = BleTransport(link, self.plug.address)
        try:
            await dev.handshake()
        except BaseException:
            await self.__aexit__(None, None, None)
            raise
        return dev

    async def __aexit__(self, *exc: object) -> None:
        if self._client is not None:
            await self._client.__aexit__(*exc)
            self._client = None
