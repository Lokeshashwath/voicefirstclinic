"""Passwords (argon2id), JWT access tokens (EdDSA/Ed25519), opaque tokens, CSRF."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from app.core.config import get_settings

_hasher = PasswordHasher()  # argon2id with library defaults (RFC 9106 recommended profile)

JWT_ALGORITHM = "EdDSA"
JWT_ISSUER = "clinical-copilot"
JWT_AUDIENCE = "clinical-copilot-api"

# A valid hash of a random password, verified on unknown-user logins to keep timing uniform.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def unusable_password_hash() -> str:
    """Hash of a random secret nobody knows (invited users before they set a password)."""
    return _hasher.hash(secrets.token_urlsafe(32))


# --- JWT keys -----------------------------------------------------------------


def _write_dev_keypair(private_path: Path, public_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    private_path.parent.mkdir(parents=True, exist_ok=True)
    private_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    public_path.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    with contextlib.suppress(OSError):  # Windows has no POSIX modes
        private_path.chmod(0o600)


@dataclass(frozen=True)
class JwtKeys:
    private: Ed25519PrivateKey
    public: Ed25519PublicKey
    kid: str
    previous: dict[str, Ed25519PublicKey] = field(default_factory=dict)  # kid -> key, during rotation


@lru_cache
def get_jwt_keys() -> JwtKeys:
    settings = get_settings()
    priv_path, pub_path = settings.jwt_private_key_file, settings.jwt_public_key_file
    if not priv_path.exists():
        if settings.app_env in ("development", "test"):
            _write_dev_keypair(priv_path, pub_path)
        else:
            raise RuntimeError(f"JWT private key not found at {priv_path}")
    private = serialization.load_pem_private_key(priv_path.read_bytes(), password=None)
    if not isinstance(private, Ed25519PrivateKey):
        raise RuntimeError("JWT private key must be Ed25519")
    public = private.public_key()
    raw = public.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    previous: dict[str, Ed25519PublicKey] = {}
    for path in filter(None, (p.strip() for p in settings.jwt_previous_public_key_files.split(","))):
        key = serialization.load_pem_public_key(Path(path).read_bytes())
        if not isinstance(key, Ed25519PublicKey):
            raise RuntimeError("Previous JWT public keys must be Ed25519")
        kraw = key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        previous[hashlib.sha256(kraw).hexdigest()[:16]] = key
    return JwtKeys(
        private=private, public=public, kid=hashlib.sha256(raw).hexdigest()[:16], previous=previous
    )


def _verification_key(token: str) -> Ed25519PublicKey:
    """The current key, or a previous one named by the token's kid (tokens signed before a rotation)."""
    keys = get_jwt_keys()
    kid = jwt.get_unverified_header(token).get("kid")
    if kid and kid != keys.kid and kid in keys.previous:
        return keys.previous[kid]
    return keys.public


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    organization_id: uuid.UUID | None
    session_id: uuid.UUID
    expires_at: datetime


def create_access_token(user_id: uuid.UUID, organization_id: uuid.UUID | None, session_id: uuid.UUID) -> str:
    settings = get_settings()
    keys = get_jwt_keys()
    now = datetime.now(UTC)
    payload = {
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "sub": str(user_id),
        "org": str(organization_id) if organization_id else None,
        "sid": str(session_id),
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(seconds=settings.access_token_ttl_seconds),
        "jti": secrets.token_hex(8),
    }
    return jwt.encode(payload, keys.private, algorithm=JWT_ALGORITHM, headers={"kid": keys.kid})


def decode_access_token(token: str) -> AccessClaims:
    """Raises jwt.PyJWTError on any problem (signature, expiry, audience, algorithm)."""
    data = jwt.decode(
        token,
        _verification_key(token),
        algorithms=[JWT_ALGORITHM],
        audience=JWT_AUDIENCE,
        issuer=JWT_ISSUER,
        options={"require": ["exp", "iat", "sub", "sid", "aud", "iss"]},
    )
    return AccessClaims(
        user_id=uuid.UUID(data["sub"]),
        organization_id=uuid.UUID(data["org"]) if data.get("org") else None,
        session_id=uuid.UUID(data["sid"]),
        expires_at=datetime.fromtimestamp(data["exp"], UTC),
    )


# --- Partner API client tokens (OAuth 2.0 client credentials; Phase 6.5) ---

PARTNER_AUDIENCE = "clinical-copilot-partner-api"
PARTNER_TOKEN_TTL_S = 900


@dataclass(frozen=True)
class ClientClaims:
    client_id: uuid.UUID
    organization_id: uuid.UUID
    scopes: frozenset[str]


def create_client_token(client_id: uuid.UUID, organization_id: uuid.UUID, scopes: list[str]) -> str:
    keys = get_jwt_keys()
    now = datetime.now(UTC)
    payload = {
        "iss": JWT_ISSUER,
        "aud": PARTNER_AUDIENCE,
        "sub": f"client:{client_id}",
        "org": str(organization_id),
        "scope": " ".join(sorted(scopes)),
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(seconds=PARTNER_TOKEN_TTL_S),
        "jti": secrets.token_hex(8),
    }
    return jwt.encode(payload, keys.private, algorithm=JWT_ALGORITHM, headers={"kid": keys.kid})


def decode_client_token(token: str) -> ClientClaims:
    data = jwt.decode(
        token,
        _verification_key(token),
        algorithms=[JWT_ALGORITHM],
        audience=PARTNER_AUDIENCE,
        issuer=JWT_ISSUER,
        options={"require": ["exp", "iat", "sub", "aud", "iss"]},
    )
    sub_ = str(data["sub"])
    if not sub_.startswith("client:"):
        raise jwt.InvalidTokenError("not a client token")
    return ClientClaims(
        client_id=uuid.UUID(sub_.removeprefix("client:")),
        organization_id=uuid.UUID(data["org"]),
        scopes=frozenset(str(data.get("scope", "")).split()),
    )


# --- Opaque tokens (refresh, email verification, password reset, invites, WS tickets) ---


def new_opaque_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Tokens are high-entropy, so a fast keyed hash is appropriate (not a password hash)."""
    key = get_settings().secret_key.encode()
    return hmac.new(key, token.encode(), hashlib.sha256).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
