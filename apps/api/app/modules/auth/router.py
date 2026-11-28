from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Header, Request, Response, status

from app.core.config import get_settings
from app.core.db import utcnow
from app.core.deps import CurrentUserDep, DbSession
from app.core.errors import AppError, Forbidden, Unauthorized
from app.core.rate_limit import rate_limit
from app.core.security import constant_time_equals
from app.modules.audit.service import audit
from app.modules.auth import mfa, service
from app.modules.auth.models import AuthSession
from app.modules.auth.schemas import (
    AcceptInviteRequest,
    EmailRequest,
    LoginRequest,
    MeResponse,
    MessageResponse,
    MfaChallengeResponse,
    MfaCodeRequest,
    MfaCodesResponse,
    MfaDisableRequest,
    MfaLoginRequest,
    MfaSetupResponse,
    MfaStatus,
    RegisterRequest,
    ResetPasswordRequest,
    TokenRequest,
    TokenResponse,
)
from app.modules.users.models import User

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE = "cc_refresh"
CSRF_COOKIE = "cc_csrf"
REFRESH_PATH = "/api/v1/auth"

_settings = get_settings()
_strict = rate_limit("auth_strict", limit=_settings.rate_limit_auth_strict_per_minute, window_seconds=60)
_login = rate_limit("auth_login", limit=_settings.rate_limit_login_per_minute, window_seconds=60)
_register = rate_limit("auth_register", limit=_settings.rate_limit_register_per_hour, window_seconds=3600)


def _set_session_cookies(response: Response, refresh_token: str) -> None:
    settings = get_settings()
    max_age = settings.refresh_token_ttl_days * 86400
    response.set_cookie(
        REFRESH_COOKIE,
        refresh_token,
        max_age=max_age,
        path=REFRESH_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
    )
    response.set_cookie(
        CSRF_COOKIE,
        secrets.token_urlsafe(24),
        max_age=max_age,
        path="/",
        httponly=False,
        secure=settings.cookie_secure,
        samesite="strict",
    )


def _clear_session_cookies(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_PATH)
    response.delete_cookie(CSRF_COOKIE, path="/")


def _check_csrf(csrf_cookie: str | None, csrf_header: str | None) -> None:
    if not csrf_cookie or not csrf_header or not constant_time_equals(csrf_cookie, csrf_header):
        raise Forbidden("Missing or invalid CSRF token")


@router.post(
    "/register",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MessageResponse,
    dependencies=[Depends(_register)],
)
async def register(data: RegisterRequest, request: Request, session: DbSession) -> MessageResponse:
    await service.register(session, request, data)
    return MessageResponse(message="If this email can be registered, a verification link has been sent.")


@router.post("/verify-email", response_model=MessageResponse, dependencies=[Depends(_strict)])
async def verify_email(data: TokenRequest, request: Request, session: DbSession) -> MessageResponse:
    await service.verify_email(session, request, data.token)
    return MessageResponse(message="Email verified. You can now sign in.")


@router.post(
    "/resend-verification",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MessageResponse,
    dependencies=[Depends(_strict)],
)
async def resend_verification(data: EmailRequest, request: Request, session: DbSession) -> MessageResponse:
    await service.resend_verification(session, request, str(data.email))
    return MessageResponse(message="If the account needs verification, a new link has been sent.")


@router.post("/login", response_model=TokenResponse | MfaChallengeResponse, dependencies=[Depends(_login)])
async def login(
    data: LoginRequest, request: Request, response: Response, session: DbSession
) -> TokenResponse | MfaChallengeResponse:
    issued = await service.login(session, request, str(data.email), data.password)
    if isinstance(issued, service.MfaChallenge):
        return MfaChallengeResponse(challenge=issued.token)
    _set_session_cookies(response, issued.refresh_token)
    return TokenResponse(access_token=issued.access_token, expires_in=issued.expires_in, user=issued.user)


@router.post("/login/mfa", response_model=TokenResponse, dependencies=[Depends(_login)])
async def login_mfa(
    data: MfaLoginRequest, request: Request, response: Response, session: DbSession
) -> TokenResponse:
    issued = await service.complete_mfa_login(session, request, data.challenge, data.code)
    _set_session_cookies(response, issued.refresh_token)
    return TokenResponse(access_token=issued.access_token, expires_in=issued.expires_in, user=issued.user)


async def _account(session: DbSession, user: CurrentUserDep) -> User:
    account = await session.get(User, user.id, with_for_update=True)
    assert account is not None
    return account


@router.get("/mfa", response_model=MfaStatus)
async def mfa_status(user: CurrentUserDep, session: DbSession) -> MfaStatus:
    account = await _account(session, user)
    auth = await session.get(AuthSession, user.session_id)
    until = (
        auth.mfa_verified_at + timedelta(minutes=get_settings().step_up_window_minutes)
        if auth is not None and auth.mfa_verified_at is not None and account.mfa_enabled
        else None
    )
    required = user.organization_id is not None and await mfa.org_requires_mfa(session, user.organization_id)
    return MfaStatus(
        enabled=account.mfa_enabled,
        recovery_codes_left=len(account.mfa_recovery_hashes),
        required_by_organization=required,
        step_up_valid_until=until,
    )


@router.post("/mfa/setup", response_model=MfaSetupResponse, dependencies=[Depends(_strict)])
async def mfa_setup(user: CurrentUserDep, session: DbSession) -> MfaSetupResponse:
    secret, uri = mfa.begin_setup(await _account(session, user))
    return MfaSetupResponse(secret=secret, otpauth_uri=uri)


@router.post("/mfa/enable", response_model=MfaCodesResponse, dependencies=[Depends(_strict)])
async def mfa_enable(
    data: MfaCodeRequest, request: Request, user: CurrentUserDep, session: DbSession
) -> MfaCodesResponse:
    codes = mfa.enable(await _account(session, user), data.code)
    auth = await session.get(AuthSession, user.session_id)
    if auth is not None:
        auth.mfa_verified_at = utcnow()
    await audit(
        session,
        request=request,
        action="auth.mfa_enable",
        organization_id=user.organization_id,
        actor_user_id=user.id,
    )
    return MfaCodesResponse(recovery_codes=codes)


@router.post("/mfa/disable", response_model=MessageResponse, dependencies=[Depends(_strict)])
async def mfa_disable(
    data: MfaDisableRequest, request: Request, user: CurrentUserDep, session: DbSession
) -> MessageResponse:
    mfa.disable(await _account(session, user), data.password, data.code)
    await audit(
        session,
        request=request,
        action="auth.mfa_disable",
        organization_id=user.organization_id,
        actor_user_id=user.id,
    )
    return MessageResponse(message="Two-factor authentication is off.")


@router.post("/mfa/recovery-codes", response_model=MfaCodesResponse, dependencies=[Depends(_strict)])
async def mfa_new_codes(
    data: MfaCodeRequest, request: Request, user: CurrentUserDep, session: DbSession
) -> MfaCodesResponse:
    account = await _account(session, user)
    if not account.mfa_enabled or mfa.check_code(account, data.code, allow_recovery=False) is None:
        raise AppError("Enter a current code from your authenticator app.")
    codes = mfa.regenerate_codes(account)
    await audit(
        session,
        request=request,
        action="auth.mfa_recovery_codes",
        organization_id=user.organization_id,
        actor_user_id=user.id,
    )
    return MfaCodesResponse(recovery_codes=codes)


@router.post("/step-up", response_model=MfaStatus, dependencies=[Depends(_strict)])
async def step_up(
    data: MfaCodeRequest, request: Request, user: CurrentUserDep, session: DbSession
) -> MfaStatus:
    """Prove the second factor again before approving or signing."""
    account = await _account(session, user)
    if not account.mfa_enabled or mfa.check_code(account, data.code) is None:
        await audit(
            session,
            request=request,
            action="auth.step_up",
            outcome="denied",
            organization_id=user.organization_id,
            actor_user_id=user.id,
        )
        await session.commit()
        raise AppError("That code is not valid.")
    auth = await session.get(AuthSession, user.session_id)
    assert auth is not None
    auth.mfa_verified_at = utcnow()
    await audit(
        session,
        request=request,
        action="auth.step_up",
        organization_id=user.organization_id,
        actor_user_id=user.id,
    )
    return await mfa_status(user, session)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    request: Request,
    response: Response,
    session: DbSession,
    cc_refresh: Annotated[str | None, Cookie()] = None,
    cc_csrf: Annotated[str | None, Cookie()] = None,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> TokenResponse:
    _check_csrf(cc_csrf, x_csrf_token)
    if not cc_refresh:
        raise Unauthorized("No active session")
    issued = await service.refresh(session, request, cc_refresh)
    _set_session_cookies(response, issued.refresh_token)
    return TokenResponse(access_token=issued.access_token, expires_in=issued.expires_in, user=issued.user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    session: DbSession,
    cc_refresh: Annotated[str | None, Cookie()] = None,
    cc_csrf: Annotated[str | None, Cookie()] = None,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> Response:
    _check_csrf(cc_csrf, x_csrf_token)
    await service.logout(session, request, cc_refresh)
    _clear_session_cookies(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post(
    "/forgot-password",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MessageResponse,
    dependencies=[Depends(_strict)],
)
async def forgot_password(data: EmailRequest, request: Request, session: DbSession) -> MessageResponse:
    await service.forgot_password(session, request, str(data.email))
    return MessageResponse(message="If an account exists for this email, a reset link has been sent.")


@router.post("/reset-password", response_model=MessageResponse, dependencies=[Depends(_strict)])
async def reset_password(data: ResetPasswordRequest, request: Request, session: DbSession) -> MessageResponse:
    await service.reset_password(session, request, data.token, data.new_password)
    return MessageResponse(message="Password updated. Please sign in with your new password.")


@router.post("/accept-invite", response_model=MessageResponse, dependencies=[Depends(_strict)])
async def accept_invite(data: AcceptInviteRequest, request: Request, session: DbSession) -> MessageResponse:
    await service.accept_invite(session, request, data.token, data.password, data.full_name)
    return MessageResponse(message="Account activated. You can now sign in.")


@router.get("/me", response_model=MeResponse)
async def me(user: CurrentUserDep, session: DbSession) -> MeResponse:
    db_user = await session.get(User, user.id)
    assert db_user is not None
    return await service.build_me(session, db_user)
