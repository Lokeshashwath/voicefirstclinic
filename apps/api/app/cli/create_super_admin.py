"""Create a platform super admin (no organization) and email them an invitation to set their password.

    uv run python -m app.cli.create_super_admin --email ops@example.com --name "Platform Operator"

The account cannot sign in until the invitation is accepted (password set by the person, never by this tool).
Super admins manage plans, subscriptions and tenants; every action is audited.
"""

from __future__ import annotations

import argparse
import asyncio
import secrets

from sqlalchemy import select

from app.core.db import get_sessionmaker
from app.core.email import send_email
from app.core.security import hash_password
from app.modules.auth.service import _link, create_invite_token
from app.modules.users.models import Role, User, UserRole


async def create(email: str, name: str) -> None:
    async with get_sessionmaker()() as session:
        if (await session.execute(select(User.id).where(User.email == email))).first():
            raise SystemExit(f"A user with {email} already exists.")
        role = (
            await session.execute(
                select(Role.id).where(Role.key == "super_admin", Role.organization_id.is_(None))
            )
        ).scalar_one()
        user = User(
            organization_id=None,
            email=email,
            full_name=name,
            password_hash=hash_password(
                secrets.token_urlsafe(32)
            ),  # unusable until the invitation is accepted
            status="invited",
        )
        session.add(user)
        await session.flush()
        session.add(UserRole(user_id=user.id, role_id=role, organization_id=None))
        token = await create_invite_token(session, user.id)
        await session.commit()
    await send_email(
        email,
        "You are a platform administrator for AI Clinical Copilot",
        f"Set your password to activate the account:\n{_link('/accept-invite', token)}\n\n"
        "Platform administrators manage plans and organizations. Every action is audited.",
    )
    print(f"Invitation sent to {email}.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", required=True)
    args = parser.parse_args()
    asyncio.run(create(args.email.strip().lower(), args.name.strip()))


if __name__ == "__main__":
    main()
