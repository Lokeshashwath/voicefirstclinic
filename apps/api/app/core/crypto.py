"""Field encryption (AES-256-GCM) and blind indexes (HMAC-SHA256).

Ciphertext format (bytes): b"v1" | key_id(1 byte) | nonce(12) | ciphertext+tag
The key id allows master-key rotation (see DEPLOYMENT.md § 9). Objects in storage use
per-object data keys wrapped by the same master key (ADR-0012, Phase 2+).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import unicodedata
from functools import lru_cache
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings

_VERSION = b"v1"


class CryptoError(Exception):
    pass


@lru_cache
def _keys() -> dict[int, AESGCM]:
    """Current key plus earlier keys still accepted for decryption during a rotation."""
    s = get_settings()
    keys = {s.encryption_key_id: AESGCM(s.master_key_bytes)}
    for item in filter(None, (p.strip() for p in s.encryption_previous_keys.split(","))):
        kid, _, b64 = item.partition(":")
        raw = base64.b64decode(b64)
        if not kid.isdigit() or len(raw) != 32:
            raise CryptoError("ENCRYPTION_PREVIOUS_KEYS must be id:base64 of 32-byte keys")
        if int(kid) != s.encryption_key_id:
            keys.setdefault(int(kid), AESGCM(raw))
    return keys


def current_key_id() -> int:
    return get_settings().encryption_key_id


def key_id_of(blob: bytes) -> int:
    return int(blob[2])


@lru_cache
def _blind_key() -> bytes:
    return get_settings().blind_index_key_bytes


def encrypt_bytes(plaintext: bytes, associated_data: bytes | None = None) -> bytes:
    nonce = os.urandom(12)
    kid = current_key_id()
    return _VERSION + bytes([kid]) + nonce + _keys()[kid].encrypt(nonce, plaintext, associated_data)


def decrypt_bytes(blob: bytes, associated_data: bytes | None = None) -> bytes:
    if len(blob) < 3 + 12 + 16 or blob[:2] != _VERSION:
        raise CryptoError("Unsupported ciphertext format")
    key = _keys().get(blob[2])
    if key is None:
        raise CryptoError("Unknown encryption key id")
    nonce, body = blob[3:15], blob[15:]
    return key.decrypt(nonce, body, associated_data)


def encrypt_str(value: str | None) -> bytes | None:
    return None if value is None else encrypt_bytes(value.encode("utf-8"))


def decrypt_str(blob: bytes | None) -> str | None:
    return None if blob is None else decrypt_bytes(bytes(blob)).decode("utf-8")


def encrypt_json(value: Any) -> bytes | None:
    if value is None:
        return None
    return encrypt_bytes(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def decrypt_json(blob: bytes | None) -> Any:
    return None if blob is None else json.loads(decrypt_bytes(bytes(blob)))


def blind_index(value: str | None, *, purpose: str) -> bytes | None:
    """Deterministic keyed hash for equality search on encrypted fields.

    ``purpose`` domain-separates indexes (a phone hash never equals an email hash).
    """
    if value is None or value == "":
        return None
    msg = f"{purpose}:{value}".encode()
    return hmac.new(_blind_key(), msg, hashlib.sha256).digest()


def normalize_phone(phone: str | None, default_country_code: str = "91") -> str | None:
    """Digits only, with country code. '098450 12345' -> '919845012345'."""
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    if not digits:
        return None
    if digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = default_country_code + digits.lstrip("0")
    elif len(digits) == 10:
        digits = default_country_code + digits
    return digits


def normalize_email(email: str | None) -> str | None:
    return email.strip().lower() if email else None


def normalize_name(name: str) -> str:
    """Lower-case, accent-stripped, single-spaced: used for trigram search."""
    folded = unicodedata.normalize("NFKD", name)
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", folded).strip().lower()
