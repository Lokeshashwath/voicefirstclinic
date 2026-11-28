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
from app.core.errors import Forbidden, Unauthorized
from app.core.security import decode_access_token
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
