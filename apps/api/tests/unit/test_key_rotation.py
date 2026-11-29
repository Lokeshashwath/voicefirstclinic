"""Phase 6.7: master-key and JWT-key rotation."""

from __future__ import annotations

import base64
import os

import pytest

from app.core import crypto
from app.core.config import get_settings


def _reset() -> None:
    crypto._keys.cache_clear()


def test_old_ciphertext_still_decrypts_after_rotation(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    old_key, old_id = s.encryption_master_key, s.encryption_key_id
    blob = crypto.encrypt_bytes(b"synthetic", b"aad")
    assert crypto.key_id_of(blob) == old_id
    new_key = base64.b64encode(os.urandom(32)).decode()
    monkeypatch.setattr(s, "encryption_master_key", new_key)
    monkeypatch.setattr(s, "encryption_key_id", old_id + 1)
    monkeypatch.setattr(s, "encryption_previous_keys", f"{old_id}:{old_key}")
    _reset()
    try:
        assert crypto.decrypt_bytes(blob, b"aad") == b"synthetic"  # old data readable during the rotation
        fresh = crypto.encrypt_bytes(b"synthetic", b"aad")
        assert crypto.key_id_of(fresh) == old_id + 1
        monkeypatch.setattr(s, "encryption_previous_keys", "")
        _reset()
        with pytest.raises(crypto.CryptoError):
            crypto.decrypt_bytes(blob, b"aad")  # once the old key is retired, only re-encrypted data reads
        assert crypto.decrypt_bytes(fresh, b"aad") == b"synthetic"
    finally:
        monkeypatch.undo()
        _reset()


def test_tokens_signed_with_the_previous_jwt_key_verify(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pathlib
    import uuid

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app.core import security

    s = get_settings()
    token = security.create_access_token(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
    old_pub = pathlib.Path(str(tmp_path)) / "old_pub.pem"
    old_pub.write_bytes(
        security.get_jwt_keys().public.public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    new_priv = pathlib.Path(str(tmp_path)) / "new_priv.pem"
    new_priv.write_bytes(
        Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    monkeypatch.setattr(s, "jwt_private_key_file", new_priv)
    monkeypatch.setattr(s, "jwt_previous_public_key_files", str(old_pub))
    security.get_jwt_keys.cache_clear()
    try:
        assert security.decode_access_token(token).user_id  # signed before the rotation, still valid
        new_token = security.create_access_token(uuid.uuid4(), None, uuid.uuid4())
        assert security.decode_access_token(new_token).organization_id is None
    finally:
        monkeypatch.undo()
        security.get_jwt_keys.cache_clear()
