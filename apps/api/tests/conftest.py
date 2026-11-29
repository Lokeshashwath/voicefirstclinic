"""Test fixtures. Uses the dedicated *_test database and Redis DB 15 — never the dev database.

Synthetic data only (Faker en_IN). Each test uses fresh random emails, so tests are independent
without truncating tables.
"""

from __future__ import annotations

import base64
import os
import re
import tempfile
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

# --- environment must be set before importing the app ----------------------------------------
_TMP = tempfile.mkdtemp(prefix="cc-test-")
_PG_HOST = os.environ.get("TEST_PG_HOST", "127.0.0.1:5442")
_REDIS = os.environ.get("TEST_REDIS_URL", "redis://:redis_dev_pw@127.0.0.1:6389/15")
_OWNER_PW = os.environ.get("TEST_PG_OWNER_PASSWORD", "owner_dev_pw")
os.environ.update(
    {
        "APP_ENV": "test",
        "EMAIL_BACKEND": "memory",
        "STORAGE_BACKEND": "memory",
        "JOB_RUNNER": "inline",
        "DATABASE_URL": f"postgresql+asyncpg://app_user:app_dev_pw@{_PG_HOST}/clinicalcopilot_test",
        "DATABASE_OWNER_URL": f"postgresql+asyncpg://app_owner:{_OWNER_PW}@{_PG_HOST}/clinicalcopilot_test",
        "REDIS_URL": _REDIS,
        "SECRET_KEY": "test-secret-key-not-for-production-use-0123456789",
        "ENCRYPTION_MASTER_KEY": base64.b64encode(b"k" * 32).decode(),
        "BLIND_INDEX_KEY": base64.b64encode(b"b" * 32).decode(),
        "JWT_PRIVATE_KEY_FILE": os.path.join(_TMP, "jwt_private.pem"),
        "JWT_PUBLIC_KEY_FILE": os.path.join(_TMP, "jwt_public.pem"),
        "APP_BASE_URL": "http://testserver",
        "ALLOWED_ORIGINS": "http://testserver",
        "COOKIE_SECURE": "false",
        "AI_ALLOW_MOCK": "true",
        # Consent is required in tests, whatever the developer's .env says (demo mode is tested explicitly).
        "DEMO_SKIP_CONSENT": "false",
        # Never let the suite reach a real vendor with the developer's keys from .env (billed calls).
        "SARVAM_API_KEY": "",
        "ANTHROPIC_API_KEY": "",
        "OPENAI_API_KEY": "",
        # ...and route every capability to the mocks, whatever the developer's .env selects.
        "AI_ASR_PROVIDER": "mock",
        "AI_LANGID_PROVIDER": "mock",
        "AI_MT_PROVIDER": "mock",
        "AI_TTS_PROVIDER": "mock",
        "AI_LLM_PROVIDER": "mock",
        "AI_EXTRACTION_PROVIDER": "mock",
        "SUPPORTED_LANGUAGES": "en,hi,bn,gu,kn,ml,mr,or,pa,ta,te,as,brx,doi,kok,ks,mai,mni,ne,sa,sat,sd,ur",
        "LOG_LEVEL": "INFO",
        "SYNC_WORKER_INLINE": "false",
        # New organizations start on Enterprise in tests; billing tests change plans through the admin API.
        "SIGNUP_PLAN": "enterprise",  # tests drive the EHR sync worker explicitly
    }
)
for key in list(os.environ):
    if key.startswith("AI_") and "__" in key:
        del os.environ[key]
# Opt-in live LLM acceptance run (billed): LIVE_LLM=openai uv run pytest tests/ai_validation/test_rx_golden.py
# Only the LLM is routed to the vendor, with the key read from .env; everything else stays on the mocks.
if os.environ.get("LIVE_LLM"):
    os.environ["AI_LLM_PROVIDER"] = os.environ["LIVE_LLM"]
    os.environ.pop(f"{os.environ['LIVE_LLM'].upper()}_API_KEY", None)

import pytest  # noqa: E402
from faker import Faker  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.core.email import memory_outbox  # noqa: E402

fake = Faker("en_IN")
Faker.seed(1234)

STRONG_PASSWORD = "Correct-Horse-Battery-42"


def _migrate_test_database() -> None:
    import asyncio

    from alembic import command
    from alembic.config import Config

    async def reset() -> None:
        engine = create_async_engine(os.environ["DATABASE_OWNER_URL"])
        async with engine.begin() as conn:
            assert (await conn.execute(text("select current_database()"))).scalar_one().endswith("_test")
            await conn.execute(text("DROP SCHEMA public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
        await engine.dispose()

    asyncio.run(reset())
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = Config(os.path.join(here, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(here, "migrations"))
    os.environ["ALEMBIC_DATABASE_URL"] = os.environ["DATABASE_OWNER_URL"]
    command.upgrade(cfg, "head")

    # The global medicine catalogue (development sample), as `python -m app.modules.medicines.seed` loads it.
    from app.modules.medicines.seed import seed_dev_sample

    asyncio.run(seed_dev_sample(os.environ["DATABASE_OWNER_URL"]))


def pytest_configure(config: pytest.Config) -> None:  # runs once, before any event loop exists
    _migrate_test_database()


@pytest.fixture(scope="session")
async def app() -> Any:
    from app.main import create_app

    return create_app()


@pytest.fixture(autouse=True)
async def _clean_state() -> None:
    from app.core.redis import get_redis

    await get_redis().flushdb()
    memory_outbox.clear()


@pytest.fixture
async def client(app: Any) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


@pytest.fixture
async def owner_conn() -> AsyncIterator[Any]:
    """Superuser/owner connection for assertions that need to bypass RLS."""
    engine = create_async_engine(os.environ["DATABASE_OWNER_URL"])
    async with engine.connect() as conn:
        yield conn
    await engine.dispose()


@pytest.fixture
async def app_conn() -> AsyncIterator[Any]:
    """Raw connection as the application role (RLS enforced)."""
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.connect() as conn:
        yield conn
    await engine.dispose()


# --- helpers ------------------------------------------------------------------------------------


def token_from_last_email(to: str) -> str:
    msg = memory_outbox.last_to(to)
    assert msg is not None, f"no email sent to {to}"
    match = re.search(r"token=([A-Za-z0-9_\-]+)", msg.body)
    assert match, "no token link in email"
    return match.group(1)


def unique_email(prefix: str = "dr") -> str:
    return f"{prefix}.{uuid.uuid4().hex[:10]}@example.com"


@dataclass
class Account:
    email: str
    password: str
    access_token: str
    user: dict[str, Any]
    client: AsyncClient

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token}"}

    @property
    def org_id(self) -> str:
        return str(self.user["organization"]["id"])


async def register_verified(
    client: AsyncClient, *, email: str | None = None, org_name: str | None = None
) -> str:
    email = email or unique_email()
    r = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": f"Dr {fake.first_name()} {fake.last_name()}",
            "email": email,
            "password": STRONG_PASSWORD,
            "organization_name": org_name or f"{fake.last_name()} Clinic",
            "organization_type": "clinic",
        },
    )
    assert r.status_code == 202, r.text
    r = await client.post("/api/v1/auth/verify-email", json={"token": token_from_last_email(email)})
    assert r.status_code == 200, r.text
    return email


async def login(client: AsyncClient, email: str, password: str = STRONG_PASSWORD) -> Account:
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    body = r.json()
    return Account(
        email=email, password=password, access_token=body["access_token"], user=body["user"], client=client
    )


@pytest.fixture
async def doctor(client: AsyncClient) -> Account:
    """A verified doctor who is also org admin of a fresh clinic."""
    email = await register_verified(client)
    return await login(client, email)


@pytest.fixture
async def other_org_doctor(app: Any) -> AsyncIterator[Account]:
    """A doctor in a DIFFERENT organization, with its own cookie jar."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        email = await register_verified(c)
        yield await login(c, email)


async def invite_and_activate(admin: Account, roles: list[str]) -> Account:
    email = unique_email(roles[0])
    r = await admin.client.post(
        "/api/v1/users",
        headers=admin.headers,
        json={"email": email, "full_name": fake.name(), "roles": roles},
    )
    assert r.status_code == 201, r.text
    token = token_from_last_email(email)
    r = await admin.client.post(
        "/api/v1/auth/accept-invite", json={"token": token, "password": STRONG_PASSWORD}
    )
    assert r.status_code == 200, r.text
    return await login(admin.client, email)


def synthetic_patient(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "given_name": fake.first_name(),
        "family_name": fake.last_name(),
        "date_of_birth": fake.date_of_birth(minimum_age=1, maximum_age=90).isoformat(),
        "gender": "female",
        "phone": f"+91 98{fake.numerify('########')}",
        "preferred_language": "kn",
        "address": {"city": "Mysuru", "state": "Karnataka", "pincode": "570001"},
        "emergency_contact": {"name": fake.name(), "relation": "spouse", "phone": "+91 9000000000"},
    }
    data.update(overrides)
    return data
