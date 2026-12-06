"""Pure-stdlib RFC 6238 TOTP (Two-Factor Authentication) helper for Crafty Neko."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
import struct
import threading
import time
import urllib.parse

_REPLAY_LOCK = threading.Lock()
_LAST_USED_STEP: dict[str, int] = {}


def generate_secret(num_bytes: int = 20) -> str:
    """Return a Base32-encoded TOTP secret without padding (compatible with Google Authenticator / Authy)."""
    raw = secrets.token_bytes(num_bytes)
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def _normalize_b32(secret: str) -> bytes:
    clean = secret.strip().replace(" ", "").upper()
    pad = (-len(clean)) % 8
    return base64.b32decode(clean + ("=" * pad), casefold=True)


def generate_totp(secret: str, for_time: float | None = None, step: int = 30, digits: int = 6) -> str:
    """Compute a 6-digit RFC 6238 TOTP code for the given Unix timestamp."""
    key = _normalize_b32(secret)
    counter = int((time.time() if for_time is None else for_time) // step)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10**digits)).zfill(digits)


def verify_totp(
    secret: str,
    code: str,
    window: int = 1,
    step: int = 30,
    replay_key: str = "",
    db_username: str = "",
) -> bool:
    """Verify a 6-digit TOTP code allowing +/- `window` steps, blocking replay in memory and SQLite."""
    clean_code = (code or "").strip().replace(" ", "").replace("-", "")
    if not clean_code.isdigit() or len(clean_code) != 6 or not secret:
        return False
    now = time.time()
    base_step = int(now // step)
    for delta in range(-window, window + 1):
        cand_step = base_step + delta
        try:
            expected = generate_totp(secret, for_time=cand_step * step, step=step)
        except (binascii.Error, ValueError):
            return False
        if hmac.compare_digest(clean_code, expected):
            if db_username:
                import db

                if not db.try_consume_totp_step(db_username, cand_step):
                    return False
            if replay_key:
                with _REPLAY_LOCK:
                    prev = _LAST_USED_STEP.get(replay_key, -1)
                    if cand_step <= prev:
                        return False
                    _LAST_USED_STEP[replay_key] = cand_step
                    while len(_LAST_USED_STEP) > 512:
                        _LAST_USED_STEP.pop(next(iter(_LAST_USED_STEP)))
            return True
    return False


def build_otpauth_uri(username: str, secret: str, issuer: str = "Crafty Neko") -> str:
    label = urllib.parse.quote(f"{issuer}:{username}")
    params = urllib.parse.urlencode(
        {
            "secret": secret,
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": "6",
            "period": "30",
        }
    )
    return f"otpauth://totp/{label}?{params}"
