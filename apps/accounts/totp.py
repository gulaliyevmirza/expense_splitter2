"""RFC 6238 TOTP (Google Authenticator / Authy compatible) using Python stdlib only."""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

PERIOD = 30
DIGITS = 6
ISSUER = "Expense Splitter"


def generate_secret(num_bytes: int = 20) -> str:
    return base64.b32encode(secrets.token_bytes(num_bytes)).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    cleaned = secret.strip().upper().replace(" ", "")
    padding = "=" * ((8 - len(cleaned) % 8) % 8)
    return base64.b32decode(cleaned + padding, casefold=True)


def totp_at(secret: str, counter: int) -> str:
    key = _decode_secret(secret)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10**DIGITS)
    return f"{code_int:0{DIGITS}d}"


def current_totp(secret: str, now: float | None = None) -> str:
    return totp_at(secret, int((now if now is not None else time.time()) // PERIOD))


def verify_totp(secret: str, code: str, window: int = 1, now: float | None = None) -> bool:
    code = (code or "").strip().replace(" ", "")
    if not (len(code) == DIGITS and code.isdigit()):
        return False
    step = int((now if now is not None else time.time()) // PERIOD)
    for delta in range(-window, window + 1):
        if hmac.compare_digest(totp_at(secret, step + delta), code):
            return True
    return False


def provisioning_uri(secret: str, email: str) -> str:
    label = quote(f"{ISSUER}:{email}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(ISSUER)}&digits={DIGITS}&period={PERIOD}"


def generate_recovery_codes(count: int = 8) -> list[str]:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    codes = []
    for _ in range(count):
        raw = "".join(secrets.choice(alphabet) for _ in range(8))
        codes.append(f"{raw[:4]}-{raw[4:]}")
    return codes
