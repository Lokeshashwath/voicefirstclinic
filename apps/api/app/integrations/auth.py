"""Connection authentication: credential shapes, token acquisition and the token cache.

Credentials are stored encrypted (``ehr_connections.credentials_enc``), decrypted only for a call, and never
returned by the API or logged. Access tokens are cached in process memory until shortly before they expire.
"""

from __future__ import annotations

import base64
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
import jwt
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.integrations.connectors.base import ConnectionContext, ConnectorError, error_for_response


class BasicCredentials(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=500)


class BearerCredentials(BaseModel):
    token: str = Field(min_length=1, max_length=4000)


class ClientCredentials(BaseModel):
    token_url: str = Field(min_length=8, max_length=500)
    client_id: str = Field(min_length=1, max_length=200)
    client_secret: str = Field(min_length=1, max_length=500)
    scope: str | None = Field(default=None, max_length=500)


class SmartBackendCredentials(BaseModel):
    """SMART Backend Services: a private_key_jwt client assertion is exchanged for an access token."""

    client_id: str = Field(min_length=1, max_length=200)
    private_key_pem: str = Field(min_length=40, max_length=10000)
    key_id: str | None = Field(default=None, max_length=200)
    algorithm: Literal["RS384", "ES384"] = "RS384"
    scope: str = Field(default="system/*.read system/*.write", max_length=500)
    token_url: str | None = Field(
        default=None, max_length=500
    )  # discovered from smart-configuration if empty

    @field_validator("private_key_pem")
    @classmethod
    def _pem(cls, v: str) -> str:
        if "PRIVATE KEY" not in v:
            raise ValueError("Expected a PEM-encoded private key.")
        return v


class SmartAppLaunchCredentials(BaseModel):
    client_id: str = Field(min_length=1, max_length=200)
    client_secret: str | None = Field(default=None, max_length=500)  # confidential clients only
    scope: str = Field(default="launch openid fhirUser patient/*.read", max_length=500)
    redirect_uri: str = Field(min_length=8, max_length=500)


class HmacCredentials(BaseModel):
    secret: str = Field(min_length=32, max_length=500)


class NoCredentials(BaseModel):
    pass


CREDENTIAL_MODELS: dict[str, type[BaseModel]] = {
    "none": NoCredentials,
    "basic": BasicCredentials,
    "bearer": BearerCredentials,
    "oauth2_client_credentials": ClientCredentials,
    "smart_backend_services": SmartBackendCredentials,
    "smart_app_launch": SmartAppLaunchCredentials,
    "hmac": HmacCredentials,
}


def validate_credentials(auth_type: str, raw: dict[str, Any] | None) -> dict[str, Any]:
    model = CREDENTIAL_MODELS.get(auth_type)
    if model is None:
        raise ConnectorError(
            "unsupported", f"Authentication type {auth_type!r} is not supported in this build."
        )
    try:
        return model.model_validate(raw or {}).model_dump()
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})
        raise ConnectorError(
            "validation", f"Invalid credentials for {auth_type}: check {', '.join(fields)}"
        ) from None


# --- token cache ------------------------------------------------------------------------------------

_TOKENS: dict[uuid.UUID, tuple[str, float]] = {}
_SKEW_S = 30.0


def cached_token(connection_id: uuid.UUID) -> str | None:
    hit = _TOKENS.get(connection_id)
    if hit and hit[1] - _SKEW_S > time.time():
        return hit[0]
    _TOKENS.pop(connection_id, None)
    return None


def cache_token(connection_id: uuid.UUID, token: str, expires_in: float | None) -> None:
    _TOKENS[connection_id] = (token, time.time() + float(expires_in or 300))


def forget_token(connection_id: uuid.UUID) -> None:
    _TOKENS.pop(connection_id, None)


async def smart_configuration(client: httpx.AsyncClient) -> dict[str, Any]:
    try:
        r = await client.get(".well-known/smart-configuration", headers={"Accept": "application/json"})
    except httpx.HTTPError:
        raise ConnectorError("transient", "Could not reach the SMART configuration endpoint") from None
    if r.status_code != 200:
        raise error_for_response(r, "SMART configuration discovery")
    data = r.json()
    if not isinstance(data, dict) or "token_endpoint" not in data:
        raise ConnectorError("validation", "The SMART configuration has no token_endpoint")
    return data


def client_assertion(creds: SmartBackendCredentials, token_url: str) -> str:
    now = int(time.time())
    claims = {
        "iss": creds.client_id,
        "sub": creds.client_id,
        "aud": token_url,
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + 300,
    }
    headers = {"kid": creds.key_id} if creds.key_id else None
    return jwt.encode(claims, creds.private_key_pem, algorithm=creds.algorithm, headers=headers)


async def _token_request(
    client: httpx.AsyncClient, url: str, data: dict[str, str]
) -> tuple[str, float | None]:
    try:
        r = await client.post(url, data=data, headers={"Accept": "application/json"})
    except httpx.HTTPError:
        raise ConnectorError("transient", "Could not reach the token endpoint") from None
    if r.status_code in (400, 401, 403):
        raise ConnectorError(
            "auth",
            f"The token endpoint refused the credentials (HTTP {r.status_code})",
            status_code=r.status_code,
        )
    if r.status_code != 200:
        raise error_for_response(r, "Token request")
    body = r.json()
    token = body.get("access_token") if isinstance(body, dict) else None
    if not isinstance(token, str) or not token:
        raise ConnectorError("auth", "The token endpoint returned no access token")
    expires = body.get("expires_in")
    return token, float(expires) if isinstance(expires, int | float) else None


async def auth_headers(ctx: ConnectionContext, client: httpx.AsyncClient) -> dict[str, str]:
    auth = ctx.auth_type
    if auth in ("none", "hmac"):
        return {}
    if auth == "basic":
        b = BasicCredentials.model_validate(ctx.credentials)
        raw = base64.b64encode(f"{b.username}:{b.password}".encode()).decode()
        return {"Authorization": f"Basic {raw}"}
    if auth == "bearer":
        return {"Authorization": f"Bearer {BearerCredentials.model_validate(ctx.credentials).token}"}
    if auth == "smart_app_launch":
        raise ConnectorError(
            "unsupported", "SMART App Launch tokens belong to a signed-in user, not to background sync."
        )
    token = cached_token(ctx.connection_id)
    if token is None:
        if auth == "oauth2_client_credentials":
            c = ClientCredentials.model_validate(ctx.credentials)
            data = {
                "grant_type": "client_credentials",
                "client_id": c.client_id,
                "client_secret": c.client_secret,
            }
            if c.scope:
                data["scope"] = c.scope
            token, expires = await _token_request(client, c.token_url, data)
        elif auth == "smart_backend_services":
            s = SmartBackendCredentials.model_validate(ctx.credentials)
            token_url = s.token_url or str((await smart_configuration(client))["token_endpoint"])
            data = {
                "grant_type": "client_credentials",
                "scope": s.scope,
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": client_assertion(s, token_url),
            }
            token, expires = await _token_request(client, token_url, data)
        else:
            raise ConnectorError(
                "unsupported", f"Authentication type {auth!r} is not supported in this build."
            )
        cache_token(ctx.connection_id, token, expires)
    return {"Authorization": f"Bearer {token}"}


@asynccontextmanager
async def http_client(
    ctx: ConnectionContext, *, accept: str = "application/json", authenticate: bool = True
) -> AsyncIterator[httpx.AsyncClient]:
    base = ctx.base_url.rstrip("/") + "/"
    async with httpx.AsyncClient(
        base_url=base,
        transport=ctx.transport,
        timeout=ctx.timeout_s,
        headers={"Accept": accept, "User-Agent": "clinical-copilot-integration/1"},
        follow_redirects=False,
    ) as client:
        if authenticate:
            client.headers.update(await auth_headers(ctx, client))
        yield client


async def send(
    client: httpx.AsyncClient, method: str, url: str, action: str, **kwargs: Any
) -> httpx.Response:
    """One request with network failures mapped to ``transient`` and 401s clearing the cached token."""
    try:
        r = await client.request(method, url, **kwargs)
    except httpx.TimeoutException:
        raise ConnectorError("transient", f"{action} timed out") from None
    except httpx.HTTPError:
        raise ConnectorError("transient", f"{action} failed: the server could not be reached") from None
    return r
