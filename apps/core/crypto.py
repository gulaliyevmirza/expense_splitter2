"""FIN protection helpers (SEC-3): Fernet field encryption + keyed HMAC for uniqueness."""

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet
from django.conf import settings


def _derive(label: str) -> bytes:
    return hashlib.sha256(f"{label}:{settings.SECRET_KEY}".encode()).digest()


def _fernet() -> Fernet:
    key = settings.FIN_ENCRYPTION_KEY
    if key:
        return Fernet(key.encode() if isinstance(key, str) else key)
    if not settings.DEBUG:
        raise RuntimeError("FIN_ENCRYPTION_KEY is required when DEBUG is off.")
    return Fernet(base64.urlsafe_b64encode(_derive("fin-encryption")))


def encrypt_text(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_text(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


def keyed_hash(value: str) -> str:
    if settings.FIN_HMAC_KEY:
        key = settings.FIN_HMAC_KEY.encode()
    elif not settings.DEBUG:
        raise RuntimeError("FIN_HMAC_KEY is required when DEBUG is off.")
    else:
        key = _derive("fin-hmac")
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()
