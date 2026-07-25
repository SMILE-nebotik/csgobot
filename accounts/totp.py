from __future__ import annotations

import hashlib
import hmac
import json
import struct
import time
from base64 import b64decode
from pathlib import Path
from typing import Tuple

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


def code_from_mafile_path(path: str | Path) -> Tuple[str, str]:
    """Read a `.maFile`, return (account_name, shared_secret) for the
    AccountDialog "load .maFile" button to fill the form with."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data.get("account_name", ""), data["shared_secret"]
