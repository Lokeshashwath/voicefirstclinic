"""Request dependencies: current user, permission checks, tenant-bound DB session."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import dataclass, field
from typing import Annotated, Any

import jwt
import structlog
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session, set_tenant, utcnow
from app.core.errors import Forbidden, RateLimited, Unauthorized
from app.core.security import PARTNER_AUDIENCE, decode_access_token, decode_client_token
from app.modules.auth.models import AuthSession
from app.modules.users.models import Permission, Role, RolePermission, User, UserRole

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    organization_id: uuid.UUID | None
    session_id: uuid.UUID
    email: str
    full_name: str
    status: str
    roles: frozenset[str] = field(default_factory=frozenset)
    permissions: frozenset[str] = field(default_factory=frozenset)

    @property
    def is_super_admin(self) -> bool:
        return "super_admin" in self.roles

    def has(self, permission: str) -> bool:
        return permission in self.permissions

    @property
    def org_id(self) -> uuid.UUID:
        if self.organization_id is None:
            raise Forbidden("This action requires an organization account")
        return self.organization_id


async def _load_roles(
    session: AsyncSession, user_id: uuid.UUID, organization_id: uuid.UUID | None
) -> tuple[frozenset[str], frozenset[str]]:
    # roles has global-read RLS (system roles + this organization's custom roles): bind the tenant first.
    await set_tenant(session, organization_id)
    rows = (
        await session.execute(
            select(Role.key, Permission.key)
            .join(UserRole, UserRole.role_id == Role.id)
            .outerjoin(RolePermission, RolePermission.role_id == Role.id)
            .outerjoin(Permission, Permission.id == RolePermission.permission_id)
            .where(UserRole.user_id == user_id)
        )
    ).all()
    roles = frozenset(r for r, _ in rows)
    perms = frozenset(p for _, p in rows if p)
    return roles, perms


def _audience(token: str) -> str | None:
    try:
        aud = jwt.decode(token, options={"verify_signature": False}).get("aud")
    except jwt.PyJWTError:
        return None
    return aud if isinstance(aud, str) else None


async def _partner_client(request: Request, session: AsyncSession, token: str) -> CurrentUser:
    """A partner API client (OAuth client credentials): scopes are permissions; rate limited per client."""
    from app.core.redis import get_redis
    from app.modules.admin.models import ApiClient
    from app.modules.organizations.models import Organization

    try:
        claims = decode_client_token(token)
    except jwt.PyJWTError as exc:
        raise Unauthorized("Invalid or expired token", headers={"WWW-Authenticate": "Bearer"}) from exc
    await set_tenant(session, claims.organization_id)
    client = await session.get(ApiClient, claims.client_id)
    org = await session.get(Organization, claims.organization_id)
    if client is None or client.revoked_at is not None or client.organization_id != claims.organization_id:
        raise Unauthorized("This API client is not active")
    if org is None or org.status != "active":
        raise Unauthorized("This organization's account is not active")
    window = int(utcnow().timestamp() // 60)
    key = f"rl:client:{client.id}:{window}"
    count = await get_redis().incr(key)
    if count == 1:
        await get_redis().expire(key, 120)
    if count > client.rate_limit_per_minute:
        raise RateLimited("Rate limit exceeded for this API client", headers={"Retry-After": "60"})
    client.last_used_at = utcnow()
    request.state.user_id = client.id
    structlog.contextvars.bind_contextvars(api_client_id=str(client.id), organization_id=str(org.id))
    scopes = frozenset(claims.scopes & frozenset(client.scopes))
    return CurrentUser(
        id=client.id,
        organization_id=client.organization_id,
        session_id=client.id,
        email=f"client:{client.client_id}",
        full_name=client.name,
        status="active",
        roles=frozenset({"api_client"}),
        permissions=scopes,
    )


async def get_current_user(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session, scope="function")],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> CurrentUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise Unauthorized("Missing bearer token", headers={"WWW-Authenticate": "Bearer"})
    try:
        claims = decode_access_token(credentials.credentials)
    except jwt.PyJWTError as exc:
        if _audience(credentials.credentials) == PARTNER_AUDIENCE:  # verified fully in _partner_client
            return await _partner_client(request, session, credentials.credentials)
        raise Unauthorized("Invalid or expired token", headers={"WWW-Authenticate": "Bearer"}) from exc

    row = (
        await session.execute(
            select(User, AuthSession.revoked_at, AuthSession.expires_at)
            .join(AuthSession, AuthSession.user_id == User.id)
            .where(User.id == claims.user_id, AuthSession.id == claims.session_id)
        )
    ).first()
    if row is None:
        raise Unauthorized("Session not found")
    user, revoked_at, expires_at = row
    if revoked_at is not None or expires_at <= utcnow():
        raise Unauthorized("Session has ended")
    if user.deleted_at is not None or user.status != "active":
        raise Unauthorized("Account is not active")
    if user.organization_id != claims.organization_id:
        raise Unauthorized("Token organization mismatch")

    roles, perms = await _load_roles(session, user.id, user.organization_id)
    request.state.user_id = user.id
    structlog.contextvars.bind_contextvars(
        user_id=str(user.id), organization_id=str(user.organization_id or "")
    )
    return CurrentUser(
        id=user.id,
        organization_id=user.organization_id,
        session_id=claims.session_id,
        email=user.email,
        full_name=user.full_name,
        status=user.status,
        roles=roles,
        permissions=perms,
    )


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


def require(*permissions: str) -> Callable[..., Coroutine[Any, Any, CurrentUser]]:
    """Dependency factory: the current user must hold ALL listed permissions."""

    async def _checker(user: CurrentUserDep) -> CurrentUser:
        missing = [p for p in permissions if not user.has(p)]
        if missing:
            raise Forbidden()
        return user

    return _checker


async def get_tenant_session(
    user: CurrentUserDep, session: Annotated[AsyncSession, Depends(get_session, scope="function")]
) -> AsyncIterator[AsyncSession]:
    """Same request session, bound to the user's organization for PostgreSQL RLS."""
    await set_tenant(session, user.org_id)
    yield session


TenantSession = Annotated[AsyncSession, Depends(get_tenant_session, scope="function")]
DbSession = Annotated[AsyncSession, Depends(get_session, scope="function")]
