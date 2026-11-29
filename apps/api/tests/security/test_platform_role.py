"""Phase 6.3 follow-up: the platform console runs as a narrower DB role that cannot reach clinical data."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import get_sessionmaker, platform_role_name, use_platform_role
from app.modules.billing.router import get_platform_session

CLINICAL = (
    "patients",
    "patient_identifiers",
    "clinical_notes",
    "prescriptions",
    "transcripts",
    "translations",
    "discharge_summaries",
    "medical_documents",
    "external_records",
)


async def test_platform_role_reaches_platform_tables_only() -> None:
    async with get_sessionmaker()() as session:
        await use_platform_role(session)
        assert (await session.execute(text("SELECT current_user"))).scalar_one() == platform_role_name()
        await session.execute(text("SELECT count(*) FROM plans"))
        await session.execute(text("SELECT count(*) FROM organizations"))
        await session.rollback()
        # a new transaction keeps the role (SET LOCAL is re-applied on begin)
        assert (await session.execute(text("SELECT current_user"))).scalar_one() == platform_role_name()
        await session.rollback()

    for table in CLINICAL:
        async with get_sessionmaker()() as session:
            await use_platform_role(session)
            with pytest.raises(DBAPIError, match="permission denied"):
                await session.execute(text(f"SELECT 1 FROM {table} LIMIT 1"))


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT phone_enc FROM users LIMIT 1",
        "SELECT mfa_secret_enc FROM users LIMIT 1",
        "SELECT password_hash FROM users LIMIT 1",
        "SELECT credentials_enc FROM ehr_connections LIMIT 1",
        "DELETE FROM audit_logs",
    ],
)
async def test_secret_columns_and_audit_deletion_are_refused(sql: str) -> None:
    async with get_sessionmaker()() as session:
        await use_platform_role(session)
        with pytest.raises(DBAPIError, match="permission denied"):
            await session.execute(text(sql))


async def test_platform_endpoints_use_the_role() -> None:
    async with get_sessionmaker()() as session:
        gen = get_platform_session(object(), session)  # type: ignore[arg-type]
        bound = await anext(gen)
        assert (await bound.execute(text("SELECT current_user"))).scalar_one() == platform_role_name()
        await session.rollback()
