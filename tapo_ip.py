"""Full local control of a provisioned Tapo TPAP plug over Wi-Fi -- no cloud, no account.

Once on the network the plug stops advertising BLE, but it speaks the SAME TPAP protocol
over HTTP (discovery reports encrypt_type "TPAP" lv 2, port 80, owner "" = not cloud-bound).
The SPAKE2+ handshake and AES-128-CCM session are identical to the BLE path (reused from
tapo_tpap.py); only the transport differs:

  handshake   POST /               Content-Type application/json   body = {"method":"login","params":{...}}
              (three messages: discover -> pake_register -> pake_share, over one keep-alive connection)
  commands    POST /stok=<token>/ds  Content-Type application/octet-stream
              body     = BE32(seq) || AES128CCM(ciphertext || tag)
              response = BE32(seq) || AES128CCM(ciphertext || tag)

The setup passcode is derived from the plug's MAC (HKDF-SHA256 with a fixed app secret),
so nothing here needs the plug's credentials or the TP-Link cloud.

  python tapo_ip.py <ip> info
  python tapo_ip.py <ip> call get_current_power
  python tapo_ip.py <ip> call get_energy_usage
  python tapo_ip.py <ip> on            # relay control
  python tapo_ip.py <ip> off
  python tapo_ip.py <ip> call set_device_info '{"device_on": true}'
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import secrets
import struct
import sys
import time
import uuid

import aiohttp

import tapo_tpap as tp


class TapoHttp:
    def __init__(self, session: aiohttp.ClientSession, ip: str, port: int = 80):
        self.session = session
        self.base = f"http://{ip}:{port}"
        self.cipher: tp.SessionCipher | None = None
        self.stok = ""
        self.seq = 0

    async def _login(self, params: dict) -> dict:
        body = {"method": "login", "params": params}
        tp.log(">> login", json.dumps(body))
        async with self.session.post(self.base + "/", json=body,
                                     headers={"Content-Type": "application/json"}) as r:
            resp = json.loads(await r.text())
        tp.log("<< login", json.dumps(resp)[:400])
        if resp.get("error_code", resp.get("err_code", 0)) != 0:
            raise RuntimeError(f"handshake rejected: {resp}")
        return resp.get("result") or {}

    async def handshake(self) -> None:
        disc = await self._login({"sub_method": "discover"})
        passcode = tp.derive_passcode(disc["mac"])

        user_random = tp.b64e(secrets.token_bytes(32))
        reg = await self._login({
            "sub_method": "pake_register", "username": tp.USERNAME, "user_random": user_random,
            "cipher_suites": [1], "encryption": ["aes_128_ccm"], "passcode_type": "default_userpw",
        })
        if reg.get("cipher_suites", 1) not in (1, 3, 6) or reg.get("extra_crypt"):
            raise RuntimeError(f"unsupported SPAKE2+ parameters from device: {reg}")

        context = hashlib.sha256(tp.SPAKE_CONTEXT_TAG + tp.b64d(user_random) + tp.b64d(reg["dev_random"])).digest()
        spake = tp.Spake2Plus(passcode, tp.b64d(reg["dev_salt"]), reg.get("iterations", 10000), context)
        user_confirm, dev_confirm, ke = spake.finish(tp.b64d(reg["dev_share"]))

        share = await self._login({
            "sub_method": "pake_share",
            "user_share": tp.b64e(spake.X.encode()), "user_confirm": tp.b64e(user_confirm),
        })
        if tp.b64d(share["dev_confirm"]) != dev_confirm:
            raise RuntimeError("device confirmation failed (wrong passcode / MAC?)")

        self.cipher = tp.SessionCipher(ke)
        self.stok = share["stok"]
        self.seq = share.get("start_seq", 0)

    async def call(self, method: str, params=None) -> dict:
        assert self.cipher is not None
        seq = self.seq
        self.seq += 1
        req = {"method": method, "requestTimeMils": int(time.time() * 1000), "terminalUUID": str(uuid.uuid4())}
        if params is not None:
            req["params"] = params
        plain = json.dumps(req, separators=(",", ":")).encode()
        tp.log(">> call", plain.decode()[:300])
        body = struct.pack(">i", seq) + self.cipher.encrypt(plain, seq)
        async with self.session.post(f"{self.base}/stok={self.stok}/ds", data=body,
                                     headers={"Content-Type": "application/octet-stream",
                                              "Accept": "application/octet-stream"}) as r:
            raw = await r.read()
        rseq = struct.unpack_from(">i", raw, 0)[0]
        resp = json.loads(self.cipher.decrypt(raw[4:], rseq).decode())
        tp.log("<< call", json.dumps(resp)[:300])
        return resp


async def run(args) -> None:
    timeout = aiohttp.ClientTimeout(total=15)
    connector = aiohttp.TCPConnector(force_close=False, limit=1)  # one keep-alive connection
    async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
        dev = TapoHttp(session, args.ip, args.port)
        await dev.handshake()
        print("Secure session established.", file=sys.stderr)

        if args.command == "info":
            print(json.dumps(tp.decode_b64_fields(tp.check(await dev.call("get_device_info"), "info")), indent=2))
        elif args.command in ("on", "off"):
            tp.check(await dev.call("set_device_info", {"device_on": args.command == "on"}), args.command)
            print(f"relay {args.command}")
        elif args.command == "call":
            params = json.loads(args.params) if args.params else None
            print(json.dumps(tp.decode_b64_fields(await dev.call(args.method, params)), indent=2))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("ip")
    p.add_argument("--port", type=int, default=80)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("info")
    sub.add_parser("on")
    sub.add_parser("off")
    c = sub.add_parser("call")
    c.add_argument("method")
    c.add_argument("params", nargs="?")
    args = p.parse_args()
    tp.VERBOSE = args.verbose
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
