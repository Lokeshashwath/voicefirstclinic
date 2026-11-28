"""Two-factor authentication (TOTP + recovery codes), sign-in challenges, and step-up before approving.

- Setup: a secret is generated and stored encrypted but inactive until the user proves a code.
- Sign-in: a correct password for an MFA user returns a short-lived challenge (Redis, 5 minutes, 5 attempts);
  the session is issued only after a valid code or an unused recovery code.
- Step-up: approving or signing a clinical document needs a second factor proven within the configured window,
  when the user has MFA. An organization can require MFA for everyone who approves or signs.
"""

from __future__ import annotations

import json
import secrets
import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.crypto import decrypt_str, encrypt_str
from app.core.db import get_session, utcnow
from app.core.deps import CurrentUser, get_current_user
from app.core.errors import AppError, Unauthorized
from app.core.redis import get_redis
from app.core.security import verify_password
from app.core.totp import hash_recovery_code, new_recovery_codes, new_secret, provisioning_uri, verify
from app.modules.auth.models import AuthSession
from app.modules.organizations.models import Organization
from app.modules.users.models import User

CHALLENGE_TTL_S = 300
CHALLENGE_ATTEMPTS = 5
APPROVER_PERMISSIONS = frozenset({"note:approve", "rx:sign", "discharge:approve"})


class MfaError(AppError):
    status_code, code, title = 403, "step_up_required", "Confirm it is you"


class MfaSetupRequired(AppError):
    status_code, code, title = 403, "mfa_setup_required", "Two-factor authentication required"


def _pepper() -> str:
    return get_settings().secret_key


def check_code(user: User, code: str, *, allow_recovery: bool = True) -> str | None:
    """Returns "totp" or "recovery" when the code is valid (and consumes it), else None."""
    secret = decrypt_str(user.mfa_secret_enc) if user.mfa_secret_enc else None
    if secret:
        step = verify(secret, code, last_step=user.mfa_last_step)
        if step is not None:
            user.mfa_last_step = step
            return "totp"
    if allow_recovery and user.mfa_enabled:
        h = hash_recovery_code(code, _pepper())
        if h in user.mfa_recovery_hashes:
            user.mfa_recovery_hashes = [x for x in user.mfa_recovery_hashes if x != h]
            return "recovery"
    return None


def begin_setup(user: User) -> tuple[str, str]:
    if user.mfa_enabled:
        raise AppError(
            "Two-factor authentication is already on. Turn it off first to change the authenticator."
        )
    secret = new_secret()
    user.mfa_secret_enc = encrypt_str(secret)
    user.mfa_last_step = None
    return secret, provisioning_uri(secret, user.email)


def enable(user: User, code: str) -> list[str]:
    if user.mfa_enabled:
        raise AppError("Two-factor authentication is already on.")
    if not user.mfa_secret_enc or check_code(user, code, allow_recovery=False) is None:
        raise AppError("That code is not valid. Check the time on your phone and try the current code.")
    user.mfa_enabled = True
    return regenerate_codes(user)


def regenerate_codes(user: User) -> list[str]:
    codes = new_recovery_codes()
    user.mfa_recovery_hashes = [hash_recovery_code(c, _pepper()) for c in codes]
    return codes


def disable(user: User, password: str, code: str) -> None:
    if not user.mfa_enabled:
        raise AppError("Two-factor authentication is not on.")
    if not verify_password(password, user.password_hash) or check_code(user, code) is None:
        raise AppError("The password or the code is not correct.")
    user.mfa_enabled = False
    user.mfa_secret_enc = None
    user.mfa_recovery_hashes = []
    user.mfa_last_step = None


async def create_challenge(user: User) -> str:
    token = secrets.token_urlsafe(32)
    await get_redis().set(
        f"mfa:challenge:{token}", json.dumps({"user_id": str(user.id), "attempts": 0}), ex=CHALLENGE_TTL_S
    )
    return token


async def resolve_challenge(token: str) -> uuid.UUID:
    raw = await get_redis().get(f"mfa:challenge:{token}")
    if raw is None:
        raise Unauthorized("The sign-in step has expired. Sign in again.")
    data = json.loads(raw)
    if data["attempts"] >= CHALLENGE_ATTEMPTS:
        await get_redis().delete(f"mfa:challenge:{token}")
        raise Unauthorized("Too many attempts. Sign in again.")
    data["attempts"] += 1
    ttl = await get_redis().ttl(f"mfa:challenge:{token}")
    await get_redis().set(f"mfa:challenge:{token}", json.dumps(data), ex=max(int(ttl), 1))
    return uuid.UUID(data["user_id"])


async def end_challenge(token: str) -> None:
    await get_redis().delete(f"mfa:challenge:{token}")


async def org_requires_mfa(session: AsyncSession, org_id: uuid.UUID | None) -> bool:
    if org_id is None:
        return True  # platform administrators always need it once set up; enforced at their console
    org = await session.get(Organization, org_id)
    return bool(org and (org.settings or {}).get("require_mfa_for_approvers"))


async def require_step_up(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session, scope="function")],
) -> None:
    """Dependency for approve/sign endpoints."""
    account = await session.get(User, user.id)
    assert account is not None
    if not account.mfa_enabled:
        if (
            user.organization_id is not None
            and APPROVER_PERMISSIONS & user.permissions
            and await org_requires_mfa(session, user.organization_id)
        ):
            raise MfaSetupRequired(
                "Your organization requires two-factor authentication to approve or sign. Set it up first."
            )
        return
    auth = await session.get(AuthSession, user.session_id)
    window = timedelta(minutes=get_settings().step_up_window_minutes)
    if auth is None or auth.mfa_verified_at is None or utcnow() - auth.mfa_verified_at > window:
        raise MfaError("Enter a code from your authenticator app to approve or sign.")


StepUp = Depends(require_step_up)
