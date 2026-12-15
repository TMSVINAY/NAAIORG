"""Encrypted-at-rest secrets using AES-256-GCM.

The data-encryption key lives outside the database (``ORCH_SECRET_KEY_PATH``,
default ``data/secrets.key``) and is created with restrictive permissions on
first use. Database backups therefore do not contain the key.
"""

from __future__ import annotations

import base64
import hashlib
import os
import tempfile
from pathlib import Path
from typing import Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Secret, new_id, now_ms

_KEY_BYTES = 32
_NONCE_BYTES = 12
_PREFIX = "v1"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(value: str) -> bytes:
    return base64.b64decode(value.encode("ascii"))


def _key_path() -> Path:
    return get_settings().secret_key_path


def _read_key(path: Path) -> bytes:
    raw = path.read_text(encoding="ascii").strip()
    key = _unb64(raw)
    if len(key) != _KEY_BYTES:
        raise ValueError(f"secret key at {path} must be 32 bytes")
    return key


def _create_key_atomic(path: Path, key: bytes) -> bytes:
    """Create a complete key file without allowing two processes to win."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_raw = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_raw)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(_b64(key).encode("ascii") + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            return _read_key(path)
        except OSError:
            # Some filesystems do not support hard links. Fall back to an
            # exclusive create, then read the winner if another process races.
            try:
                fd = os.open(
                    str(path),
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    0o600,
                )
            except FileExistsError:
                return _read_key(path)
            with os.fdopen(fd, "wb") as handle:
                handle.write(_b64(key).encode("ascii") + b"\n")
                handle.flush()
                os.fsync(handle.fileno())
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return key
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def load_or_create_key() -> bytes:
    env_key = os.environ.get("ORCH_SECRET_KEY_B64")
    if env_key:
        key = _unb64(env_key)
        if len(key) != _KEY_BYTES:
            raise ValueError("ORCH_SECRET_KEY_B64 must decode to 32 bytes")
        return key
    path = _key_path()
    if path.exists():
        return _read_key(path)
    key = os.urandom(_KEY_BYTES)
    return _create_key_atomic(path, key)


def key_fingerprint() -> str:
    return hashlib.sha256(load_or_create_key()).hexdigest()[:16]


def _encrypt(value: str) -> str:
    key = load_or_create_key()
    nonce = os.urandom(_NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, value.encode("utf-8"), b"orch-secret")
    return f"{_PREFIX}:{_b64(nonce)}:{_b64(ciphertext)}"


def _decrypt(stored: str) -> str:
    prefix, nonce_b64, ciphertext_b64 = stored.split(":", 2)
    if prefix != _PREFIX:
        raise ValueError(f"unsupported secret format: {prefix}")
    key = load_or_create_key()
    plaintext = AESGCM(key).decrypt(
        _unb64(nonce_b64), _unb64(ciphertext_b64), b"orch-secret"
    )
    return plaintext.decode("utf-8")


def set_secret(
    db: Session,
    *,
    name: str,
    value: str,
    created_by: str,
    description: str = "",
) -> Secret:
    name = (name or "").strip()
    if not name:
        raise ValueError("secret name is required")
    if not isinstance(value, str) or value == "":
        raise ValueError("secret value is required")
    row = db.query(Secret).filter_by(name=name).first()
    if row is None:
        row = Secret(
            id=new_id("sec"),
            name=name,
            ciphertext=_encrypt(value),
            created_by=created_by,
            description=description,
        )
        db.add(row)
    else:
        row.ciphertext = _encrypt(value)
        row.description = description or row.description
        row.last_rotated_at = now_ms()
    db.commit()
    db.refresh(row)
    return row


def get_secret(db: Session, name: str) -> Optional[str]:
    row = db.query(Secret).filter_by(name=name).first()
    if row is None:
        return None
    return _decrypt(row.ciphertext)


def list_secrets(db: Session) -> list[Secret]:
    return db.query(Secret).order_by(Secret.name).all()


def secret_metadata(row: Secret) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "algorithm": row.algorithm,
        "key_version": row.key_version,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "last_rotated_at": row.last_rotated_at,
        "created_by": row.created_by,
    }


def delete_secret(db: Session, name: str) -> bool:
    row = db.query(Secret).filter_by(name=name).first()
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
