"""Encrypted object storage (ADR-0012).

Envelope encryption: every object gets a random 256-bit data key; the object is encrypted with
AES-256-GCM (object key bound as associated data), and the data key is stored only wrapped by the
master key (``core.crypto``). The bucket never sees plaintext. Destroying the wrapped key
crypto-shreds the object.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import structlog
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.crypto import decrypt_bytes, encrypt_bytes

log = structlog.get_logger(__name__)


class ObjectStore(Protocol):
    async def put(self, key: str, data: bytes) -> None: ...

    async def get(self, key: str) -> bytes: ...

    async def delete(self, key: str) -> None: ...


class MemoryStore:
    """Tests and local development without MinIO."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def put(self, key: str, data: bytes) -> None:
        self.objects[key] = data

    async def get(self, key: str) -> bytes:
        try:
            return self.objects[key]
        except KeyError as exc:
            raise FileNotFoundError(key) from exc

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)


class S3Store:
    """Any S3-compatible service (MinIO in development, AWS S3 or others in production)."""

    def __init__(self) -> None:
        import boto3
        from botocore.config import Config

        s = get_settings()
        self.bucket = s.s3_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=s.s3_endpoint or None,
            aws_access_key_id=s.s3_access_key,
            aws_secret_access_key=s.s3_secret_key,
            region_name=s.s3_region,
            config=Config(
                signature_version="s3v4", retries={"max_attempts": 3}, connect_timeout=5, read_timeout=30
            ),
        )
        self._bucket_ready = False

    def _ensure_bucket(self) -> None:
        if self._bucket_ready:
            return
        from botocore.exceptions import ClientError

        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError:
            self.client.create_bucket(Bucket=self.bucket)
            log.info("object_bucket_created", bucket=self.bucket)
        self._bucket_ready = True

    async def put(self, key: str, data: bytes) -> None:
        def _put() -> None:
            self._ensure_bucket()
            self.client.put_object(
                Bucket=self.bucket, Key=key, Body=data, ContentType="application/octet-stream"
            )

        await run_in_threadpool(_put)

    async def get(self, key: str) -> bytes:
        def _get() -> bytes:
            body = self.client.get_object(Bucket=self.bucket, Key=key)["Body"]
            return bytes(body.read())

        return await run_in_threadpool(_get)

    async def delete(self, key: str) -> None:
        await run_in_threadpool(lambda: self.client.delete_object(Bucket=self.bucket, Key=key))


@lru_cache
def get_store() -> ObjectStore:
    return MemoryStore() if get_settings().storage_backend == "memory" else S3Store()


@dataclass(frozen=True)
class StoredObject:
    key: str
    wrapped_key: bytes
    sha256: str
    size_bytes: int


def object_key(organization_id: uuid.UUID, kind: str) -> str:
    """Tenant-prefixed, unguessable key. Access always goes through the API (authorization + audit)."""
    return f"org/{organization_id}/{kind}/{uuid.uuid4().hex}"


async def put_encrypted(organization_id: uuid.UUID, kind: str, data: bytes) -> StoredObject:
    key = object_key(organization_id, kind)
    data_key = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    ciphertext = nonce + AESGCM(data_key).encrypt(nonce, data, key.encode())
    await get_store().put(key, ciphertext)
    return StoredObject(
        key=key,
        wrapped_key=encrypt_bytes(data_key, associated_data=key.encode()),
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
    )


async def get_decrypted(key: str, wrapped_key: bytes) -> bytes:
    data_key = decrypt_bytes(bytes(wrapped_key), associated_data=key.encode())
    blob = await get_store().get(key)
    return AESGCM(data_key).decrypt(blob[:12], blob[12:], key.encode())
