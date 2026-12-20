"""JSON request envelope, response checking and base64 field decoding."""

from __future__ import annotations

import base64
import binascii
import contextlib
import json
import time
import uuid
from typing import Any

from tapo_local.errors import DeviceError
from tapo_local.protocol.constants import B64_FIELDS

JsonDict = dict[str, Any]


def b64e(b: bytes) -> str:
    return base64.b64encode(b).decode()


def b64d(s: str) -> bytes:
    return base64.b64decode(s)


def encode_request(method: str, params: JsonDict | None = None) -> bytes:
    """Serialize a business request in the compact form the firmware expects."""
    req: JsonDict = {
        "method": method,
        "requestTimeMils": int(time.time() * 1000),
        "terminalUUID": str(uuid.uuid4()),
    }
    if params is not None:
        req["params"] = params
    return json.dumps(req, separators=(",", ":")).encode()


def error_code(resp: JsonDict) -> int:
    code = resp.get("error_code", resp.get("err_code", 0))
    return int(code) if code is not None else 0


def check_response(resp: JsonDict, what: str) -> JsonDict:
    """Return ``resp["result"]`` or raise :class:`DeviceError` on a non-zero error_code."""
    code = error_code(resp)
    if code != 0:
        raise DeviceError(what, code, resp)
    result = resp.get("result")
    return result if isinstance(result, dict) else {}


def decode_b64_fields(obj: Any, keys: frozenset[str] = B64_FIELDS) -> Any:
    """Recursively base64-decode the string values of ``keys`` (left as-is if not base64)."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in keys and isinstance(v, str):
                with contextlib.suppress(binascii.Error, UnicodeDecodeError):
                    v = b64d(v).decode()
            out[k] = decode_b64_fields(v, keys)
        return out
    if isinstance(obj, list):
        return [decode_b64_fields(x, keys) for x in obj]
    return obj
