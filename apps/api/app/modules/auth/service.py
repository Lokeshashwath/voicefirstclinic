"""Authentication business logic (ADR-0011).

Security properties:
- register / forgot-password / resend responses never reveal whether an account exists
- login uses a dummy hash for unknown users (uniform timing) and progressive lockout
- refresh tokens rotate on every use; reuse of a rotated token revokes the whole family
"""

from __future__ import annotations

import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import set_tenant, utcnow
from app.core.email import send_email
from app.core.errors import AppError, Unauthorized
from app.core.rate_limit import client_ip_address
from app.core.security import (
    create_access_token,
    hash_password,
    hash_token,
    new_opaque_token,
    password_needs_rehash,
    verify_password,
)
from app.modules.audit.service import audit
from app.modules.auth import mfa
from app.modules.auth.models import AuthSession, AuthToken
from app.modules.auth.schemas import MeResponse, OrganizationSummary, RegisterRequest
from app.modules.billing.service import start_subscription
from app.modules.organizations.models import Organization
from app.modules.users.models import Doctor, Permission, Role, RolePermission, User, UserRole

GENERIC_LOGIN_ERROR = (
    "Invalid email or password, or the account is temporarily locked. Try again later or reset your password."
)
ROTATION_GRACE = timedelta(seconds=15)


class EmailNotVerified(AppError):
    status_code, code, title = 403, "email_not_verified", "Please verify your email address first"


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "org"
    return f"{base}-{secrets.token_hex(3)}"


async def _issue_token(session: AsyncSession, user_id: uuid.UUID, purpose: str, ttl: timedelta) -> str:
    # One live token per purpose: invalidate older unused ones.
    await session.execute(
        update(AuthToken)
        .where(AuthToken.user_id == user_id, AuthToken.purpose == purpose, AuthToken.used_at.is_(None))
        .values(used_at=utcnow())
    )
    raw = new_opaque_token()
    session.add(
        AuthToken(user_id=user_id, purpose=purpose, token_hash=hash_token(raw), expires_at=utcnow() + ttl)
    )
    await session.flush()
    return raw


async def _consume_token(session: AsyncSession, raw: str, purpose: str) -> AuthToken:
    token = (
        await session.execute(
            select(AuthToken)
            .where(AuthToken.token_hash == hash_token(raw), AuthToken.purpose == purpose)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if token is None or token.used_at is not None or token.expires_at <= utcnow():
        raise AppError("This link is invalid or has expired. Please request a new one.")
    token.used_at = utcnow()
    return token


async def _role_ids(session: AsyncSession, keys: list[str]) -> dict[str, uuid.UUID]:
    rows = (
        await session.execute(
            select(Role.key, Role.id).where(Role.key.in_(keys), Role.organization_id.is_(None))
        )
    ).all()
    return {k: i for k, i in rows}


def _link(path: str, token: str) -> str:
    return f"{get_settings().app_base_url.rstrip('/')}{path}?token={token}"


# --- registration & verification --------------------------------------------------------


async def register(session: AsyncSession, request: Request, data: RegisterRequest) -> None:
    settings = get_settings()
    existing = (await session.execute(select(User).where(User.email == str(data.email)))).scalar_one_or_none()
    if existing is not None:
        await send_email(
            existing.email,
            "Sign-up attempt for your AI Clinical Copilot account",
            "Someone tried to create an account with this email address. If this was you, "
            "sign in or reset your password instead. If not, you can ignore this message.",
        )
        await audit(
            session,
            request=request,
            action="auth.register",
            outcome="denied",
            organization_id=existing.organization_id,
            actor_user_id=None,
            metadata={"reason": "email_exists"},
        )
        return

    org = Organization(
        name=data.organization_name,
        slug=_slugify(data.organization_name),
        org_type=data.organization_type,
        default_language=data.preferred_language,
    )
    session.add(org)
    await session.flush()

    user = User(
        organization_id=org.id,
        email=str(data.email),
        password_hash=hash_password(data.password),
        full_name=data.full_name,
        preferred_language=data.preferred_language,
        status="pending_verification",
    )
    session.add(user)
    await session.flush()

    roles = await _role_ids(session, ["org_admin", "doctor"])
    for key in ("org_admin", "doctor"):
        session.add(UserRole(user_id=user.id, role_id=roles[key], organization_id=org.id))

    await set_tenant(session, org.id)
    await start_subscription(session, org.id)
    session.add(
        Doctor(
            organization_id=org.id,
            user_id=user.id,
            registration_number=data.registration_number,
            specialization=data.specialization,
            languages_spoken=[data.preferred_language],
        )
    )

    raw = await _issue_token(
        session, user.id, "email_verify", timedelta(minutes=settings.email_token_ttl_minutes)
    )
    await audit(
        session,
        request=request,
        action="auth.register",
        organization_id=org.id,
        actor_user_id=user.id,
        resource_type="user",
        resource_id=user.id,
    )
    await send_email(
        user.email,
        "Verify your email for AI Clinical Copilot",
        f"Welcome, {user.full_name}.\n\nConfirm your email address to activate your account:\n"
        f"{_link('/verify-email', raw)}\n\nThis link expires in 24 hours.",
    )


async def verify_email(session: AsyncSession, request: Request, raw: str) -> None:
    token = await _consume_token(session, raw, "email_verify")
    user = await session.get(User, token.user_id, with_for_update=True)
    if user is None:
        raise AppError("This link is invalid or has expired. Please request a new one.")
    if user.status == "pending_verification":
        user.status = "active"
    user.email_verified_at = user.email_verified_at or utcnow()
    await audit(
        session,
        request=request,
        action="auth.verify_email",
        organization_id=user.organization_id,
        actor_user_id=user.id,
        resource_type="user",
        resource_id=user.id,
    )


async def resend_verification(session: AsyncSession, request: Request, email: str) -> None:
    user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None or user.status != "pending_verification":
        return
    raw = await _issue_token(
        session, user.id, "email_verify", timedelta(minutes=get_settings().email_token_ttl_minutes)
    )
    await send_email(
        user.email,
        "Verify your email for AI Clinical Copilot",
        f"Confirm your email address:\n{_link('/verify-email', raw)}",
    )


# --- login / sessions --------------------------------------------------------------------


@dataclass
class IssuedSession:
    access_token: str
    refresh_token: str
    expires_in: int
    user: MeResponse


async def build_me(session: AsyncSession, user: User) -> MeResponse:
    await set_tenant(session, user.organization_id)  # custom roles are visible to their organization only
    rows = (
        await session.execute(
            select(Role.key, Permission.key)
            .join(UserRole, UserRole.role_id == Role.id)
            .outerjoin(RolePermission, RolePermission.role_id == Role.id)
            .outerjoin(Permission, Permission.id == RolePermission.permission_id)
            .where(UserRole.user_id == user.id)
        )
    ).all()
    org = await session.get(Organization, user.organization_id) if user.organization_id else None
    return MeResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        preferred_language=user.preferred_language,
        status=user.status,
        mfa_enabled=user.mfa_enabled,
        roles=sorted({r for r, _ in rows}),
        permissions=sorted({p for _, p in rows if p}),
        organization=OrganizationSummary(
            id=org.id,
            name=org.name,
            org_type=org.org_type,
            operating_mode=org.operating_mode,
            default_language=org.default_language,
        )
        if org
        else None,
    )


async def _new_session(
    session: AsyncSession,
    request: Request,
    user: User,
    family_id: uuid.UUID | None = None,
    mfa_verified_at: datetime | None = None,
) -> IssuedSession:
    settings = get_settings()
    raw_refresh = new_opaque_token()
    auth_session = AuthSession(
        user_id=user.id,
        family_id=family_id or uuid.uuid4(),
        refresh_token_hash=hash_token(raw_refresh),
        user_agent=(request.headers.get("user-agent") or "")[:400] or None,
        ip=client_ip_address(request),
        last_used_at=utcnow(),
        expires_at=utcnow() + timedelta(days=settings.refresh_token_ttl_days),
        mfa_verified_at=mfa_verified_at,
    )
    session.add(auth_session)
    await session.flush()
    access = create_access_token(user.id, user.organization_id, auth_session.id)
    return IssuedSession(
        access_token=access,
        refresh_token=raw_refresh,
        expires_in=settings.access_token_ttl_seconds,
        user=await build_me(session, user),
    )


@dataclass
class MfaChallenge:
    token: str


async def _org_suspended(session: AsyncSession, user: User) -> str | None:
    if user.organization_id is None:
        return None
    org = await session.get(Organization, user.organization_id)
    return f"org_{org.status}" if org is not None and org.status != "active" else None


async def complete_mfa_login(session: AsyncSession, request: Request, token: str, code: str) -> IssuedSession:
    user_id = await mfa.resolve_challenge(token)
    user = await session.get(User, user_id, with_for_update=True)
    if user is None or not user.mfa_enabled or user.status != "active" or user.deleted_at is not None:
        raise Unauthorized(GENERIC_LOGIN_ERROR)
    kind = mfa.check_code(user, code)
    if kind is None:
        await audit(
            session,
            request=request,
            action="auth.mfa",
            outcome="denied",
            organization_id=user.organization_id,
            actor_user_id=user.id,
            metadata={"reason": "bad_code"},
        )
        await session.commit()
        raise Unauthorized("That code is not valid.")
    await mfa.end_challenge(token)
    now = utcnow()
    user.last_login_at = now
    issued = await _new_session(session, request, user, mfa_verified_at=now)
    await audit(
        session,
        request=request,
        action="auth.login",
        organization_id=user.organization_id,
        actor_user_id=user.id,
        metadata={"mfa": kind},
    )
    return issued


async def login(
    session: AsyncSession, request: Request, email: str, password: str
) -> IssuedSession | MfaChallenge:
    settings = get_settings()
    user = (
        await session.execute(select(User).where(User.email == email).with_for_update())
    ).scalar_one_or_none()
    password_ok = verify_password(password, user.password_hash if user else None)

    if user is None:
        await audit(
            session,
            request=request,
            action="auth.login",
            outcome="denied",
            metadata={"reason": "unknown_email"},
        )
        await session.commit()
        raise Unauthorized(GENERIC_LOGIN_ERROR)

    now = utcnow()
    if user.locked_until and user.locked_until > now:
        await audit(
            session,
            request=request,
            action="auth.login",
            outcome="denied",
            organization_id=user.organization_id,
            actor_user_id=user.id,
            metadata={"reason": "locked"},
        )
        await session.commit()
        raise Unauthorized(GENERIC_LOGIN_ERROR)

    if not password_ok:
        user.failed_login_count += 1
        if user.failed_login_count >= settings.login_max_failures:
            minutes = min(2 ** (user.failed_login_count - settings.login_max_failures), 60)
            user.locked_until = now + timedelta(minutes=minutes)
        await audit(
            session,
            request=request,
            action="auth.login",
            outcome="denied",
            organization_id=user.organization_id,
            actor_user_id=user.id,
            metadata={"reason": "bad_password", "failures": user.failed_login_count},
        )
        await session.commit()
        raise Unauthorized(GENERIC_LOGIN_ERROR)

    if user.deleted_at is not None or user.status in ("disabled", "invited"):
        await audit(
            session,
            request=request,
            action="auth.login",
            outcome="denied",
            organization_id=user.organization_id,
            actor_user_id=user.id,
            metadata={"reason": f"status_{user.status}"},
        )
        await session.commit()
        raise Unauthorized(GENERIC_LOGIN_ERROR)
    if user.status == "pending_verification":
        raise EmailNotVerified("Please verify your email address. Check your inbox or request a new link.")

    if org_suspended := await _org_suspended(session, user):
        await audit(
            session,
            request=request,
            action="auth.login",
            outcome="denied",
            organization_id=user.organization_id,
            actor_user_id=user.id,
            metadata={"reason": org_suspended},
        )
        await session.commit()
        raise Unauthorized("This organization's account is suspended. Contact the platform administrator.")
    user.failed_login_count = 0
    user.locked_until = None
    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    if user.mfa_enabled:
        return MfaChallenge(token=await mfa.create_challenge(user))
    user.last_login_at = now
    issued = await _new_session(session, request, user)
    await audit(
        session,
        request=request,
        action="auth.login",
        organization_id=user.organization_id,
        actor_user_id=user.id,
    )
    return issued


async def _revoke_family(session: AsyncSession, family_id: uuid.UUID, reason: str) -> None:
    await session.execute(
        update(AuthSession)
        .where(AuthSession.family_id == family_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=utcnow(), revoked_reason=reason)
    )


async def refresh(session: AsyncSession, request: Request, raw_refresh: str) -> IssuedSession:
    current = (
        await session.execute(
            select(AuthSession)
            .where(AuthSession.refresh_token_hash == hash_token(raw_refresh))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if current is None:
        raise Unauthorized("Session expired. Please sign in again.")
    now = utcnow()
    if current.rotated_at is not None:
        if now - current.rotated_at <= ROTATION_GRACE:
            # Benign race (two tabs refreshing): do not punish, the other tab has the new cookie.
            raise Unauthorized("Session was refreshed in another tab. Please retry.")
        await _revoke_family(session, current.family_id, "refresh_token_reuse")
        user = await session.get(User, current.user_id)
        await audit(
            session,
            request=request,
            action="auth.refresh_reuse_detected",
            outcome="denied",
            organization_id=user.organization_id if user else None,
            actor_user_id=current.user_id,
        )
        await session.commit()
        raise Unauthorized("Session expired. Please sign in again.")
    if current.revoked_at is not None or current.expires_at <= now:
        raise Unauthorized("Session expired. Please sign in again.")

    user = await session.get(User, current.user_id)
    if user is None or user.status != "active" or user.deleted_at is not None:
        await _revoke_family(session, current.family_id, "user_inactive")
        await session.commit()
        raise Unauthorized("Session expired. Please sign in again.")
    if await _org_suspended(session, user):
        await _revoke_family(session, current.family_id, "org_suspended")
        await session.commit()
        raise Unauthorized("This organization's account is suspended. Contact the platform administrator.")

    current.rotated_at = now
    current.revoked_at = now
    current.revoked_reason = "rotated"
    return await _new_session(
        session, request, user, family_id=current.family_id, mfa_verified_at=current.mfa_verified_at
    )


async def logout(session: AsyncSession, request: Request, raw_refresh: str | None) -> None:
    if not raw_refresh:
        return
    current = (
        await session.execute(
            select(AuthSession).where(AuthSession.refresh_token_hash == hash_token(raw_refresh))
        )
    ).scalar_one_or_none()
    if current is None:
        return
    await _revoke_family(session, current.family_id, "logout")
    user = await session.get(User, current.user_id)
    await audit(
        session,
        request=request,
        action="auth.logout",
        organization_id=user.organization_id if user else None,
        actor_user_id=current.user_id,
    )


async def revoke_all_sessions(session: AsyncSession, user_id: uuid.UUID, reason: str) -> None:
    await session.execute(
        update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=utcnow(), revoked_reason=reason)
    )


# --- password reset & invites ----------------------------------------------------------------


async def forgot_password(session: AsyncSession, request: Request, email: str) -> None:
    user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None or user.deleted_at is not None or user.status in ("disabled", "invited"):
        return
    raw = await _issue_token(
        session, user.id, "password_reset", timedelta(minutes=get_settings().password_reset_ttl_minutes)
    )
    await audit(
        session,
        request=request,
        action="auth.forgot_password",
        organization_id=user.organization_id,
        actor_user_id=user.id,
    )
    await send_email(
        user.email,
        "Reset your AI Clinical Copilot password",
        f"Use this link to choose a new password (valid for 30 minutes):\n"
        f"{_link('/reset-password', raw)}\n\nIf you did not ask for this, ignore this email.",
    )


async def reset_password(session: AsyncSession, request: Request, raw: str, new_password: str) -> None:
    token = await _consume_token(session, raw, "password_reset")
    user = await session.get(User, token.user_id, with_for_update=True)
    if user is None or user.status == "disabled":
        raise AppError("This link is invalid or has expired. Please request a new one.")
    user.password_hash = hash_password(new_password)
    user.failed_login_count = 0
    user.locked_until = None
    if user.status == "pending_verification":  # reset proves control of the mailbox
        user.status = "active"
        user.email_verified_at = utcnow()
    await revoke_all_sessions(session, user.id, "password_reset")
    await audit(
        session,
        request=request,
        action="auth.reset_password",
        organization_id=user.organization_id,
        actor_user_id=user.id,
    )


async def accept_invite(
    session: AsyncSession, request: Request, raw: str, password: str, full_name: str | None
) -> None:
    token = await _consume_token(session, raw, "invite")
    user = await session.get(User, token.user_id, with_for_update=True)
    if user is None or user.status != "invited":
        raise AppError("This invitation is invalid or has expired. Ask your administrator for a new one.")
    user.password_hash = hash_password(password)
    user.status = "active"
    user.email_verified_at = utcnow()
    if full_name:
        user.full_name = full_name
    await audit(
        session,
        request=request,
        action="auth.accept_invite",
        organization_id=user.organization_id,
        actor_user_id=user.id,
    )


async def create_invite_token(session: AsyncSession, user_id: uuid.UUID) -> str:
    return await _issue_token(session, user_id, "invite", timedelta(hours=get_settings().invite_ttl_hours))
