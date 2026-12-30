"""Authenticated encryption-at-rest and privacy helpers for Setu AA data.

Uses AES-256-GCM via ``cryptography`` with strict fail-closed key handling:
there is no hardcoded fallback key and no silent plaintext fallback.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import secrets
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

DEFAULT_KEY_ENV = "DATA_ENCRYPTION_KEY"
ENVELOPE_VERSION = 1
ENVELOPE_ALG = "AES-256-GCM"
NONCE_SIZE_BYTES = 12
KEY_SIZE_BYTES = 32


class EncryptionError(RuntimeError):
    """Raised when encryption/decryption or key loading fails."""


class EncryptionKeyError(EncryptionError):
    """Raised when the encryption key is missing or malformed."""


def generate_key() -> str:
    """Generate a new URL-safe base64-encoded 256-bit (32-byte) AES key."""
    return base64.b64encode(secrets.token_bytes(KEY_SIZE_BYTES)).decode("ascii")


def parse_key(raw_key: str) -> bytes:
    """Decode and validate a base64-encoded 256-bit AES key."""
    if not raw_key or not raw_key.strip():
        raise EncryptionKeyError(
            f"Missing encryption key. Set {DEFAULT_KEY_ENV} to a base64-encoded 32-byte key "
            "(generate one with: python -c \"import backend.storage.encryption as secure_store; print(secure_store.generate_key())\")."
        )
    try:
        key_bytes = base64.b64decode(raw_key.strip().encode("ascii"), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise EncryptionKeyError(f"Invalid base64 encoding for {DEFAULT_KEY_ENV}.") from exc

    if len(key_bytes) != KEY_SIZE_BYTES:
        raise EncryptionKeyError(
            f"{DEFAULT_KEY_ENV} must decode to exactly {KEY_SIZE_BYTES} bytes (got {len(key_bytes)})."
        )
    return key_bytes


def get_encryption_key(env_var: str = DEFAULT_KEY_ENV) -> bytes:
    """Load and validate the 256-bit encryption key from the environment."""
    return parse_key(os.getenv(env_var, ""))


def is_encrypted_envelope(obj: Any) -> bool:
    """Return True if ``obj`` matches the AES-256-GCM envelope schema."""
    return (
        isinstance(obj, dict)
        and obj.get("alg") == ENVELOPE_ALG
        and obj.get("version") == ENVELOPE_VERSION
        and isinstance(obj.get("nonce"), str)
        and isinstance(obj.get("ciphertext"), str)
    )


def encrypt_json(
    data: Any,
    *,
    aad: str = "",
    key: Optional[bytes] = None,
) -> Dict[str, Any]:
    """Encrypt a JSON-serializable object into an authenticated AES-256-GCM envelope."""
    resolved_key = key if key is not None else get_encryption_key()
    if len(resolved_key) != KEY_SIZE_BYTES:
        raise EncryptionKeyError(f"Encryption key must be exactly {KEY_SIZE_BYTES} bytes.")

    plaintext = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    nonce = secrets.token_bytes(NONCE_SIZE_BYTES)
    aad_bytes = aad.encode("utf-8") if aad else None

    ciphertext = AESGCM(resolved_key).encrypt(nonce, plaintext, aad_bytes)
    return {
        "version": ENVELOPE_VERSION,
        "alg": ENVELOPE_ALG,
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
    }


def decrypt_json(
    envelope: Dict[str, Any],
    *,
    aad: str = "",
    key: Optional[bytes] = None,
) -> Any:
    """Decrypt and authenticate an AES-256-GCM JSON envelope."""
    if not is_encrypted_envelope(envelope):
        raise EncryptionError("Data is not a valid AES-256-GCM encrypted envelope.")

    resolved_key = key if key is not None else get_encryption_key()
    if len(resolved_key) != KEY_SIZE_BYTES:
        raise EncryptionKeyError(f"Encryption key must be exactly {KEY_SIZE_BYTES} bytes.")

    try:
        nonce = base64.b64decode(envelope["nonce"].encode("ascii"), validate=True)
        ciphertext = base64.b64decode(envelope["ciphertext"].encode("ascii"), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise EncryptionError("Encrypted envelope contains invalid base64 data.") from exc

    if len(nonce) != NONCE_SIZE_BYTES:
        raise EncryptionError("Encrypted envelope contains an invalid nonce length.")

    aad_bytes = aad.encode("utf-8") if aad else None
    try:
        plaintext = AESGCM(resolved_key).decrypt(nonce, ciphertext, aad_bytes)
    except InvalidTag as exc:
        raise EncryptionError("Decryption failed: invalid key, corrupted data, or mismatched AAD.") from exc

    try:
        return json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EncryptionError("Decrypted payload is not valid JSON.") from exc


def _restrict_permissions(path: Path) -> None:
    """Best-effort restriction to owner read/write (POSIX 0o600)."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _default_aad(path: Union[str, Path]) -> str:
    return Path(path).name


def write_encrypted_json(
    path: Union[str, Path],
    data: Any,
    *,
    aad: Optional[str] = None,
    key: Optional[bytes] = None,
) -> Path:
    """Atomically write an encrypted JSON envelope to ``path``."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    envelope = encrypt_json(data, aad=aad if aad is not None else _default_aad(target), key=key)

    tmp_path = target.with_name(f".{target.name}.{secrets.token_hex(6)}.tmp")
    try:
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(envelope, fh, separators=(",", ":"))
            fh.flush()
            os.fsync(fh.fileno())
        _restrict_permissions(tmp_path)
        os.replace(tmp_path, target)
        _restrict_permissions(target)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise
    return target


def read_encrypted_json(
    path: Union[str, Path],
    *,
    aad: Optional[str] = None,
    key: Optional[bytes] = None,
) -> Any:
    """Read and decrypt an AES-256-GCM JSON envelope from ``path``."""
    target = Path(path)
    with target.open("r", encoding="utf-8") as fh:
        envelope = json.load(fh)
    return decrypt_json(envelope, aad=aad if aad is not None else _default_aad(target), key=key)


def append_encrypted_jsonl(
    path: Union[str, Path],
    record: Any,
    *,
    aad: str = "jsonl_record",
    key: Optional[bytes] = None,
) -> Path:
    """Encrypt a single record and append it as one JSONL line."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    envelope = encrypt_json(record, aad=aad, key=key)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(envelope, separators=(",", ":")) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    _restrict_permissions(target)
    return target


def read_encrypted_jsonl(
    path: Union[str, Path],
    *,
    aad: str = "jsonl_record",
    key: Optional[bytes] = None,
) -> List[Any]:
    """Read and decrypt all records from an encrypted JSONL file."""
    target = Path(path)
    if not target.exists():
        return []
    records: List[Any] = []
    with target.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if not stripped:
                continue
            records.append(decrypt_json(json.loads(stripped), aad=aad, key=key))
    return records


def secure_delete(path: Union[str, Path]) -> bool:
    """Best-effort overwrite with random bytes, fsync, and unlink ``path``.

    Note: on SSDs and copy-on-write filesystems, overwriting is defense-in-depth
    complementing encryption-at-rest (crypto-shredding via key rotation/deletion).
    """
    target = Path(path)
    if not target.exists() or not target.is_file():
        return False

    try:
        size = target.stat().st_size
        if size > 0:
            chunk_size = 64 * 1024
            with target.open("r+b") as fh:
                remaining = size
                while remaining > 0:
                    to_write = min(chunk_size, remaining)
                    fh.write(os.urandom(to_write))
                    remaining -= to_write
                fh.flush()
                os.fsync(fh.fileno())
    except OSError:
        pass

    target.unlink()
    return True


def redact_identifier(value: Optional[str]) -> str:
    """Return a short non-reversible hash for safe log correlation."""
    if not value:
        return "none"
    digest = hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:10]
    return f"id:{digest}"
