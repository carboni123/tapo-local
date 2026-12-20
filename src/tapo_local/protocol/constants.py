"""Protocol facts for TP-Link's TPAP (SPAKE2+ over BLE / HTTP).

These are properties of the device firmware and the Tapo app, not user configuration: they
were recovered from the Tapo Android app 3.20.754 (obfuscated package names noted inline).
"""

from __future__ import annotations

import hashlib
from enum import IntEnum

# --- passcode derivation (jk1.a.b) -------------------------------------------------------
PASSCODE_APP_SECRET = b"GqY5o136oa4i6VprTlMW2DpVXxmfW8"  # 30 bytes, baked into the app
PASSCODE_SALT = b"tp-kdf-salt-default-passcode"
PASSCODE_INFO = b"tp-kdf-info-default-passcode"

# --- SPAKE2+ (mj1.*, nj1.d) --------------------------------------------------------------
USERNAME = hashlib.md5(b"admin").hexdigest()  # noqa: S324 -- ib1.a.h("admin"); protocol-mandated
SPAKE_CONTEXT_TAG = b"PAKE V1"  # Spake2pBean.SPAKE2P_CONTEXT_TAG
SUPPORTED_CIPHER_SUITES = frozenset({1, 3, 6})  # all P-256 / SHA-256 variants
REQUESTED_CIPHER_SUITES = [1]
ENCRYPTION = "aes_128_ccm"
PASSCODE_TYPE = "default_userpw"
DEFAULT_PBKDF2_ITERATIONS = 10_000  # used when the device omits "iterations"
PBKDF2_OUTPUT_LEN = 80  # 40 bytes for w0, 40 for w1
USER_RANDOM_LEN = 32

# --- session cipher (SecSessionCipher / SecEncryptor) ------------------------------------
AES_KEY_SALT = b"tp-kdf-salt-aes128-key"
AES_KEY_INFO = b"tp-kdf-info-aes128-key"
AES_IV_SALT = b"tp-kdf-salt-aes128-iv"
AES_IV_INFO = b"tp-kdf-info-aes128-iv"
AES_TAG_LEN = 16

# --- P-256 curve parameters --------------------------------------------------------------
P256_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
P256_A = P256_P - 3
P256_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
P256_GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
P256_GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5

# RFC 9383 SPAKE2+ seed points for P-256 (compressed SEC1 encodings)
SPAKE_M = bytes.fromhex("02886e2f97ace46e55ba9dd7242579f2993b64e16ef3dcab95afd497333d8fa12f")
SPAKE_N = bytes.fromhex("03d8bbd6c639c62937b04d997f38c3770719c629d7014d49a24b4f98baa1292b49")

# --- BLE GATT / TSLP framing (gk1.a) -----------------------------------------------------
BLE_SERVICE_UUID = "00008641-0000-1000-8000-00805f9b34fb"
BLE_READ_UUID = "00008882-0000-1000-8000-00805f9b34fb"
BLE_WRITE_UUID = "00008883-0000-1000-8000-00805f9b34fb"
BLE_APP_MAX_MTU = 255
BLE_ATT_OVERHEAD = 5
TSLP_HEADER_LEN = 24
TSLP_CRC_PLACEHOLDER = -1832963859  # written before CRC32 is computed, then replaced
TSLP_TYPE_AUTH = 1
TSLP_TYPE_BUSINESS = 2

# Fields the firmware returns base64-encoded.
B64_FIELDS = frozenset({"ssid", "nickname"})


class SessionErrorCode(IntEnum):
    """error_code values that mean "your session is gone, log in again"."""

    SESSION_TIMEOUT = -1301
    SESSION_INVALID = -1302
    TRANSPORT_UNKNOWN = 1002
    UNKNOWN = 9999
