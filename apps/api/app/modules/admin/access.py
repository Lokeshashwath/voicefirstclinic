"""White-label branding and partner API access (Phase 6.5)."""

from __future__ import annotations

import base64
import secrets
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.core.db import set_tenant, utcnow
from app.core.deps import CurrentUser, CurrentUserDep, DbSession, TenantSession, require
from app.core.errors import AppError, NotFound, Unauthorized
from app.core.scanning import scan_upload
from app.core.security import PARTNER_TOKEN_TTL_S, create_client_token, hash_token
from app.modules.admin.models import ApiClient
from app.modules.audit.service import audit
from app.modules.billing.service import can, require_feature
from app.modules.organizations.branding import branding_of, check_color, check_domain, contrast_with_white
from app.modules.organizations.models import Organization
from app.storage.objects import get_decrypted, put_encrypted

router = APIRouter(tags=["white-label and partner access"])
OrgManager = Annotated[CurrentUser, Depends(require("org:manage"))]
MAX_LOGO_BYTES = 300 * 1024
NGINX_TEMPLATE = (Path(__file__).parent / "templates" / "tenant-domain.conf.template").read_text(
    encoding="utf-8"
)
PARTNER_SCOPES = {
    "patient:read": "Read patients and their records",
    "patient:write": "Register patients",
    "document:read": "Read approved documents and PDFs",
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --- branding --------------------------------------------------------------------------------------------


class BrandingOut(BaseModel):
    enabled: bool
    display_name: str
    primary_color: str | None
    contrast_ratio: float | None
    has_logo: bool
    custom_domain: str | None


class BrandingIn(Strict):
    display_name: str | None = Field(default=None, min_length=2, max_length=120)
    primary_color: str | None = None
    custom_domain: str | None = Field(default=None, max_length=253)


async def _branding_out(session: TenantSession, org: Organization) -> BrandingOut:
    b = branding_of(org)
    color = b.get("primary_color")
    return BrandingOut(
        enabled=await can(session, org.id, "white_label"),
        display_name=b.get("display_name") or org.name,
        primary_color=color,
        contrast_ratio=contrast_with_white(color) if color else None,
        has_logo=bool(b.get("logo_key")),
        custom_domain=b.get("custom_domain"),
    )


@router.get("/branding", response_model=BrandingOut)
async def get_branding(user: CurrentUserDep, session: TenantSession) -> BrandingOut:
    org = await session.get(Organization, user.org_id)
    assert org is not None
    return await _branding_out(session, org)


@router.get("/branding/logo", response_class=Response, responses={200: {"content": {"image/png": {}}}})
async def get_logo(user: CurrentUserDep, session: TenantSession) -> Response:
    org = await session.get(Organization, user.org_id)
    assert org is not None
    b = branding_of(org)
    if not b.get("logo_key"):
        raise NotFound("No logo")
    data = await get_decrypted(b["logo_key"], base64.b64decode(b["logo_wrapped_key"]))
    return Response(
        content=data,
        media_type=b.get("logo_mime", "image/png"),
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.put(
    "/admin/branding", response_model=BrandingOut, dependencies=[Depends(require_feature("white_label"))]
)
async def put_branding(
    data: BrandingIn, request: Request, user: OrgManager, session: TenantSession
) -> BrandingOut:
    org = await session.get(Organization, user.org_id)
    assert org is not None
    b = branding_of(org)
    changes = data.model_dump(exclude_unset=True)
    if "display_name" in changes:
        b["display_name"] = data.display_name
    if "primary_color" in changes:
        b["primary_color"] = check_color(data.primary_color) if data.primary_color else None
    if "custom_domain" in changes:
        b["custom_domain"] = check_domain(data.custom_domain) if data.custom_domain else None
    org.settings = {**(org.settings or {}), "branding": b}
    await audit(
        session,
        action="org.branding_update",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        metadata={"fields": sorted(changes)},
    )
    return await _branding_out(session, org)


@router.put(
    "/admin/branding/logo", response_model=BrandingOut, dependencies=[Depends(require_feature("white_label"))]
)
async def put_logo(
    request: Request, user: OrgManager, session: TenantSession, file: Annotated[UploadFile, File()]
) -> BrandingOut:
    data = await file.read(MAX_LOGO_BYTES + 1)
    if len(data) > MAX_LOGO_BYTES:
        raise AppError("The logo must be at most 300 KB.")
    mime = (
        "image/png"
        if data[:8] == b"\x89PNG\r\n\x1a\n"
        else "image/jpeg"
        if data[:3] == b"\xff\xd8\xff"
        else None
    )
    if mime is None:
        raise AppError("Upload a PNG or JPEG image.")
    await scan_upload(data, purpose="logo")
    stored = await put_encrypted(user.org_id, "branding", data)
    org = await session.get(Organization, user.org_id)
    assert org is not None
    b = {
        **branding_of(org),
        "logo_key": stored.key,
        "logo_wrapped_key": base64.b64encode(stored.wrapped_key).decode(),
        "logo_mime": mime,
    }
    org.settings = {**(org.settings or {}), "branding": b}
    await audit(
        session, action="org.logo_update", request=request, organization_id=user.org_id, actor_user_id=user.id
    )
    return await _branding_out(session, org)


@router.get(
    "/admin/branding/nginx", response_class=Response, responses={200: {"content": {"text/plain": {}}}}
)
async def nginx_snippet(user: OrgManager, session: TenantSession) -> Response:
    """The Nginx server block for the organization's custom domain (for the operations team to deploy)."""
    org = await session.get(Organization, user.org_id)
    assert org is not None
    domain = branding_of(org).get("custom_domain")
    if not domain:
        raise NotFound("No custom domain is set")
    return Response(content=NGINX_TEMPLATE.replace("${DOMAIN}", domain), media_type="text/plain")


# --- partner API clients ---------------------------------------------------------------------------------


class ApiClientIn(Strict):
    name: str = Field(min_length=2, max_length=120)
    scopes: list[str] = Field(min_length=1, max_length=len(PARTNER_SCOPES))
    rate_limit_per_minute: int = Field(default=120, ge=1, le=6000)


class ApiClientOut(BaseModel):
    id: uuid.UUID
    name: str
    client_id: str
    scopes: list[str]
    rate_limit_per_minute: int
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiClientCreated(ApiClientOut):
    client_secret: str  # shown once


def _cout(c: ApiClient) -> ApiClientOut:
    return ApiClientOut(
        id=c.id,
        name=c.name,
        client_id=c.client_id,
        scopes=list(c.scopes),
        rate_limit_per_minute=c.rate_limit_per_minute,
        created_at=c.created_at,
        last_used_at=c.last_used_at,
        revoked_at=c.revoked_at,
    )


def _secret() -> tuple[str, str]:
    raw = "ccs_" + secrets.token_urlsafe(32)
    return raw, hash_token(raw)


@router.get("/admin/api-clients", response_model=list[ApiClientOut])
async def list_clients(user: OrgManager, session: TenantSession) -> list[ApiClientOut]:
    rows = (
        await session.execute(
            select(ApiClient)
            .where(ApiClient.organization_id == user.org_id)
            .order_by(ApiClient.created_at.desc())
        )
    ).scalars()
    return [_cout(c) for c in rows]


@router.post(
    "/admin/api-clients",
    response_model=ApiClientCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_feature("api_access"))],
)
async def create_client(
    data: ApiClientIn, request: Request, user: OrgManager, session: TenantSession
) -> ApiClientCreated:
    unknown = sorted(set(data.scopes) - set(PARTNER_SCOPES))
    if unknown:
        raise AppError(
            f"Unknown scopes: {', '.join(unknown)}. Available: {', '.join(sorted(PARTNER_SCOPES))}"
        )
    raw, hashed = _secret()
    c = ApiClient(
        organization_id=user.org_id,
        name=data.name,
        client_id=f"cc_{user.org_id.hex}_{secrets.token_hex(6)}",
        secret_hash=hashed,
        scopes=sorted(set(data.scopes)),
        rate_limit_per_minute=data.rate_limit_per_minute,
        created_by=user.id,
    )
    session.add(c)
    await session.flush()
    await audit(
        session,
        action="api_client.create",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="api_client",
        resource_id=c.id,
        metadata={"scopes": c.scopes},
    )
    return ApiClientCreated(**_cout(c).model_dump(), client_secret=raw)


async def _client(session: TenantSession, org_id: uuid.UUID, cid: uuid.UUID) -> ApiClient:
    c = (
        await session.execute(
            select(ApiClient).where(ApiClient.organization_id == org_id, ApiClient.id == cid)
        )
    ).scalar_one_or_none()
    if c is None:
        raise NotFound("API client not found")
    return c


@router.post("/admin/api-clients/{cid}/rotate", response_model=ApiClientCreated)
async def rotate_client(
    cid: uuid.UUID, request: Request, user: OrgManager, session: TenantSession
) -> ApiClientCreated:
    c = await _client(session, user.org_id, cid)
    if c.revoked_at:
        raise AppError("This client is revoked.")
    raw, c.secret_hash = _secret()
    await audit(
        session,
        action="api_client.rotate",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="api_client",
        resource_id=c.id,
    )
    return ApiClientCreated(**_cout(c).model_dump(), client_secret=raw)


@router.delete("/admin/api-clients/{cid}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_client(
    cid: uuid.UUID, request: Request, user: OrgManager, session: TenantSession
) -> Response:
    c = await _client(session, user.org_id, cid)
    c.revoked_at = c.revoked_at or utcnow()
    await audit(
        session,
        action="api_client.revoke",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="api_client",
        resource_id=c.id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    scope: str


_basic = HTTPBasic(auto_error=False)


@router.post("/oauth/token", response_model=TokenOut)
async def oauth_token(
    request: Request,
    session: DbSession,
    basic: Annotated[HTTPBasicCredentials | None, Depends(_basic)],
    grant_type: Annotated[str, Form()],
    client_id: Annotated[str | None, Form()] = None,
    client_secret: Annotated[str | None, Form()] = None,
    scope: Annotated[str | None, Form()] = None,
) -> TokenOut:
    """OAuth 2.0 client credentials (RFC 6749 4.4). Credentials in HTTP Basic or the form body."""
    if grant_type != "client_credentials":
        raise AppError("unsupported_grant_type: only client_credentials is supported")
    cid = basic.username if basic else client_id
    secret = basic.password if basic else client_secret
    if not cid or not secret or not cid.startswith("cc_") or cid.count("_") < 2:
        raise Unauthorized("invalid_client")
    try:
        org_id = uuid.UUID(hex=cid.split("_")[1])
    except ValueError:
        raise Unauthorized("invalid_client") from None
    await set_tenant(session, org_id)
    c = (await session.execute(select(ApiClient).where(ApiClient.client_id == cid))).scalar_one_or_none()
    org = await session.get(Organization, org_id)
    if c is None or c.revoked_at is not None or not secrets.compare_digest(c.secret_hash, hash_token(secret)):
        await audit(
            session,
            action="api_client.token",
            request=request,
            organization_id=org_id,
            outcome="denied",
            metadata={"reason": "invalid_client"},
        )
        await session.commit()
        raise Unauthorized("invalid_client")
    if org is None or org.status != "active" or not await can(session, org_id, "api_access"):
        raise Unauthorized("invalid_client: API access is not enabled for this organization")
    granted = sorted(set(c.scopes) & set(scope.split())) if scope else sorted(c.scopes)
    if scope and not granted:
        raise AppError("invalid_scope")
    await audit(
        session,
        action="api_client.token",
        request=request,
        organization_id=org_id,
        actor_type="integration",
        resource_type="api_client",
        resource_id=c.id,
    )
    return TokenOut(
        access_token=create_client_token(c.id, org_id, granted),
        expires_in=PARTNER_TOKEN_TTL_S,
        scope=" ".join(granted),
    )
