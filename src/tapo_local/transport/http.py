"""TPAP over HTTP: the plug's Wi-Fi control channel.

handshake  POST /                 application/json  {"method":"login","params":{...}}
commands   POST /stok=<token>/ds  application/octet-stream
           body = BE32(seq) || AES128CCM(ciphertext || tag)   (response has the same shape)
"""

from __future__ import annotations

import json
import logging
import struct
from dataclasses import dataclass

import aiohttp

from tapo_local.errors import HandshakeError, NotConnectedError, TransportError
from tapo_local.protocol.codec import JsonDict, encode_request, error_code
from tapo_local.protocol.handshake import Session, tpap_handshake

log = logging.getLogger(__name__)

DEFAULT_PORT = 80
DEFAULT_TIMEOUT = 15.0
LOG_TRUNCATE = 400


@dataclass(frozen=True)
class HttpConfig:
    host: str
    port: int = DEFAULT_PORT
    timeout: float = DEFAULT_TIMEOUT


def new_client_session(timeout: float) -> aiohttp.ClientSession:
    """A session holding one keep-alive connection, which the handshake requires."""
    return aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=timeout),
        connector=aiohttp.TCPConnector(limit=1, force_close=False),
    )


class HttpTransport:
    def __init__(self, session: aiohttp.ClientSession, host: str, port: int = DEFAULT_PORT) -> None:
        self._http = session
        self.base = f"http://{host}:{port}"
        self._session: Session | None = None
        self._seq = 0

    @property
    def connected(self) -> bool:
        return self._session is not None

    async def _login(self, params: JsonDict) -> JsonDict:
        body = {"method": "login", "params": params}
        log.debug(">> login %s", params.get("sub_method"))
        async with self._http.post(f"{self.base}/", json=body) as r:
            text = await r.text()
        try:
            resp: JsonDict = json.loads(text)
        except json.JSONDecodeError as e:
            raise HandshakeError(f"non-JSON login response: {text[:LOG_TRUNCATE]!r}") from e
        log.debug("<< login %s", json.dumps(resp)[:LOG_TRUNCATE])
        if error_code(resp) != 0:
            raise HandshakeError(f"handshake rejected: {resp}")
        result = resp.get("result")
        return result if isinstance(result, dict) else {}

    async def handshake(self) -> None:
        self._session = await tpap_handshake(self._login)
        if not self._session.stok:
            raise HandshakeError("device did not return a session token (stok)")
        self._seq = self._session.start_seq or 0

    async def call(self, method: str, params: JsonDict | None = None) -> JsonDict:
        if self._session is None:
            raise NotConnectedError("call() before handshake()")
        seq = self._seq
        self._seq += 1
        plain = encode_request(method, params)
        log.debug(">> call %s", plain[:LOG_TRUNCATE].decode(errors="replace"))
        body = struct.pack(">i", seq) + self._session.cipher.encrypt(plain, seq)
        async with self._http.post(
            f"{self.base}/stok={self._session.stok}/ds",
            data=body,
            headers={
                "Content-Type": "application/octet-stream",
                "Accept": "application/octet-stream",
            },
        ) as r:
            raw = await r.read()
        if len(raw) < 4:
            raise TransportError(f"short response ({len(raw)} bytes) to {method}")
        (rseq,) = struct.unpack_from(">i", raw, 0)
        resp: JsonDict = json.loads(self._session.cipher.decrypt(raw[4:], rseq))
        log.debug("<< call %s", json.dumps(resp)[:LOG_TRUNCATE])
        return resp
