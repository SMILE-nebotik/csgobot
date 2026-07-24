
from __future__ import annotations

import hashlib
import hmac
import json
import struct
import time
from base64 import b64decode
from pathlib import Path

_ALPHABET = "23456789BCDFGHJKMNPQRTVWXY"


def generate_code(shared_secret_b64: str, *, timestamp: int | None = None) -> str:
    if timestamp is None:
        timestamp = int(time.time())
    key = b64decode(shared_secret_b64)
    time_step = struct.pack(">Q", timestamp // 30)
    digest = hmac.new(key, time_step, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    part = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF

    code = []
    for _ in range(5):
        code.append(_ALPHABET[part % len(_ALPHABET)])
        part //= len(_ALPHABET)
    return "".join(code)


def load_mafile(path: str | Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def code_from_mafile(path: str | Path) -> str:
    data = load_mafile(path)
    return generate_code(data["shared_secret"])


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 2:
        print("usage: python mafile_totp.py path/to/account.maFile")
        raise SystemExit(1)

    print(code_from_mafile(sys.argv[1]))
