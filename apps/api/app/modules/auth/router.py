from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Header, Request, Response, status

from app.core.config import get_settings
from app.core.deps import CurrentUserDep, DbSession
from app.core.errors import Forbidden, Unauthorized
from app.core.rate_limit import rate_limit
from app.core.security import constant_time_equals
from app.modules.auth import service
from app.modules.auth.schemas import (
    AcceptInviteRequest,
    EmailRequest,
    LoginRequest,
    MeResponse,
    MessageResponse,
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


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(_login)])
async def login(
    data: LoginRequest, request: Request, response: Response, session: DbSession
) -> TokenResponse:
    issued = await service.login(session, request, str(data.email), data.password)
    _set_session_cookies(response, issued.refresh_token)
    return TokenResponse(access_token=issued.access_token, expires_in=issued.expires_in, user=issued.user)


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
