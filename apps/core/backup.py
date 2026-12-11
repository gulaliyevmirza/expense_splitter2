"""Encrypted backups (BKP-1..5, BKP-8): DB dump + media archive, AES-256-GCM, integrity check, retention."""

import hashlib
import io
import os
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings

KEEP = {"daily": 7, "weekly": 4, "monthly": 6}
MAGIC = b"ESBK1"


class BackupError(Exception):
    pass


def _key() -> bytes:
    if settings.BACKUP_ENCRYPTION_KEY:
        key = bytes.fromhex(settings.BACKUP_ENCRYPTION_KEY)
        if len(key) != 32:
            raise BackupError("BACKUP_ENCRYPTION_KEY must be 64 hex characters (AES-256).")
        return key
    if not settings.DEBUG:
        raise BackupError("BACKUP_ENCRYPTION_KEY is required in production.")
    return hashlib.sha256(("backup:" + settings.SECRET_KEY).encode()).digest()


def encrypt_bytes(data: bytes) -> bytes:
    nonce = os.urandom(12)
    return MAGIC + nonce + AESGCM(_key()).encrypt(nonce, data, MAGIC)


def decrypt_bytes(blob: bytes) -> bytes:
    if not blob.startswith(MAGIC):
        raise BackupError("Not an Expense Splitter backup file.")
    nonce, ct = blob[len(MAGIC):len(MAGIC) + 12], blob[len(MAGIC) + 12:]
    try:
        return AESGCM(_key()).decrypt(nonce, ct, MAGIC)
    except Exception as exc:
        raise BackupError("Decryption failed (wrong key or corrupted file).") from exc


def dump_database() -> tuple[bytes, str]:
    db = settings.DATABASES["default"]
    if db["ENGINE"].endswith("sqlite3"):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "copy.sqlite3"
            src = sqlite3.connect(str(db["NAME"]))
            dst = sqlite3.connect(str(dest))
            with dst:
                src.backup(dst)
            src.close()
            dst.close()
            return dest.read_bytes(), "sqlite3"
    if db["ENGINE"].endswith("postgresql"):
        env = {**os.environ, "PGPASSWORD": db.get("PASSWORD", "")}
        cmd = ["pg_dump", "-Fc", "-h", db["HOST"], "-p", str(db["PORT"]), "-U", db["USER"], db["NAME"]]
        proc = subprocess.run(cmd, env=env, capture_output=True)
        if proc.returncode != 0:
            raise BackupError("pg_dump failed: " + proc.stderr.decode(errors="replace")[:300])
        return proc.stdout, "pgdump"
    raise BackupError("Unsupported database engine.")


def archive_media() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        root = Path(settings.MEDIA_ROOT)
        if root.exists():
            tar.add(root, arcname="media")
    return buf.getvalue()


def verify(blob: bytes, expected_sha256: str, kind: str):
    """Integrity check after each backup: decrypt, compare digest, and open the payload."""
    plain = decrypt_bytes(blob)
    if hashlib.sha256(plain).hexdigest() != expected_sha256:
        raise BackupError("Checksum mismatch.")
    if kind == "sqlite3":
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "v.sqlite3"
            p.write_bytes(plain)
            conn = sqlite3.connect(str(p))
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
            conn.close()
            if result != "ok":
                raise BackupError(f"SQLite integrity check failed: {result}")
    elif kind == "media":
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz") as tar:
            tar.getmembers()
    elif kind == "pgdump" and not plain.startswith(b"PGDMP"):
        raise BackupError("Invalid pg_dump archive header.")


def _prune_tier(directory: Path, prefix: str, keep: int):
    files = sorted(directory.glob(f"{prefix}-*.enc"), reverse=True)
    for old in files[keep:]:
        old.unlink()
        sidecar = old.with_name(old.name + ".sha256")
        if sidecar.exists():
            sidecar.unlink()


def run_backup(now: datetime | None = None) -> list[Path]:
    now = now or datetime.now()
    stamp = now.strftime("%Y%m%d-%H%M%S")
    base = Path(settings.BACKUP_DIR)
    written = []
    db_bytes, db_kind = dump_database()
    for prefix, payload, kind in (("db", db_bytes, db_kind), ("media", archive_media(), "media")):
        digest = hashlib.sha256(payload).hexdigest()
        blob = encrypt_bytes(payload)
        verify(blob, digest, kind)
        targets = ["daily"]
        if now.weekday() == 6:
            targets.append("weekly")
        if now.day == 1:
            targets.append("monthly")
        for tier in targets:
            d = base / tier
            d.mkdir(parents=True, exist_ok=True)
            os.chmod(d, 0o700)
            path = d / f"{prefix}-{stamp}.{kind}.enc"
            path.write_bytes(blob)
            os.chmod(path, 0o600)
            (d / f"{path.name}.sha256").write_text(digest)
            written.append(path)
            _prune_tier(d, prefix, KEEP[tier])
    return written


def restore_file(path: Path, dest: Path) -> Path:
    plain = decrypt_bytes(Path(path).read_bytes())
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(plain)
    return dest
