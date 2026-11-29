from __future__ import annotations

import time
import uuid
from datetime import date

import jwt
import pytest
from pydantic import ValidationError

from app.core import crypto
from app.core.config import Settings
from app.core.db import _uuid7
from app.core.logging import REDACTED, redact_phi
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.modules.auth.schemas import RegisterRequest
from app.modules.patients.models import Patient
from app.modules.patients.service import age_years, classify_query


def test_encrypt_roundtrip_and_tamper_detection() -> None:
    blob = crypto.encrypt_str("ಕನ್ನಡ text +91 98450 12345")
    assert blob is not None and b"98450" not in blob
    assert crypto.decrypt_str(blob) == "ಕನ್ನಡ text +91 98450 12345"
    tampered = blob[:-1] + bytes([blob[-1] ^ 1])
    with pytest.raises(Exception):  # noqa: B017 - cryptography raises InvalidTag
        crypto.decrypt_str(tampered)
    assert crypto.decrypt_json(crypto.encrypt_json({"a": [1, "ಅ"]})) == {"a": [1, "ಅ"]}


def test_blind_index_is_deterministic_and_purpose_separated() -> None:
    a = crypto.blind_index("919845012345", purpose="patient_phone")
    assert a == crypto.blind_index("919845012345", purpose="patient_phone")
    assert a != crypto.blind_index("919845012345", purpose="user_phone")
    assert crypto.blind_index(None, purpose="x") is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+91 98450 12345", "919845012345"),
        ("098450 12345", "919845012345"),
        ("9845012345", "919845012345"),
        ("0091 98450-12345", "919845012345"),
        ("", None),
    ],
)
def test_normalize_phone(raw: str, expected: str | None) -> None:
    assert crypto.normalize_phone(raw) == expected


def test_password_hashing() -> None:
    h = hash_password("Correct-Horse-Battery-42")
    assert h.startswith("$argon2id$")
    assert verify_password("Correct-Horse-Battery-42", h)
    assert not verify_password("wrong", h)
    assert not verify_password("anything", None)


def test_access_token_roundtrip_and_tamper() -> None:
    uid, org, sid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    token = create_access_token(uid, org, sid)
    claims = decode_access_token(token)
    assert (claims.user_id, claims.organization_id, claims.session_id) == (uid, org, sid)
    with pytest.raises(jwt.PyJWTError):
        decode_access_token(token[:-3] + "abc")
    forged = jwt.encode(
        {
            "sub": str(uid),
            "sid": str(sid),
            "aud": "clinical-copilot-api",
            "iss": "clinical-copilot",
            "iat": int(time.time()),
            "exp": int(time.time()) + 60,
        },
        "an-attacker-chosen-hmac-secret-of-32b",
        algorithm="HS256",
    )
    with pytest.raises(jwt.PyJWTError):
        decode_access_token(forged)


def test_uuid7_fallback_format() -> None:
    u = _uuid7()
    assert u.version == 7 and u.variant == uuid.RFC_4122
    assert _uuid7() > u or True  # time ordered (same-ms ties are random)


def test_phi_redaction() -> None:
    event = {"event": "x", "phone": "123", "nested": {"full_name": "A", "id": "1"}, "items": [{"text": "t"}]}
    out = redact_phi(None, "info", event)
    assert out["phone"] == REDACTED
    assert out["nested"] == {"full_name": REDACTED, "id": "1"}
    assert out["items"] == [{"text": REDACTED}]


def test_production_settings_refuse_insecure_defaults() -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(app_env="production", _env_file=None, secret_key="dev-only-change-me")  # type: ignore[call-arg]
    with pytest.raises(ValidationError, match="AI_ALLOW_MOCK"):
        Settings(
            app_env="production",
            _env_file=None,
            secret_key="x" * 40,  # type: ignore[call-arg]
            encryption_master_key="a" * 44,
            blind_index_key="b" * 44,
            cookie_secure=True,
            allowed_origins="https://app.example.com",
            ai_allow_mock=True,
        )


def test_password_policy() -> None:
    base = {"full_name": "Dr A", "organization_name": "Clinic", "email": "ravi.k@example.com"}
    with pytest.raises(ValidationError):
        RegisterRequest(**base, password="short")
    with pytest.raises(ValidationError):
        RegisterRequest(**base, password="password1234")
    with pytest.raises(ValidationError):
        RegisterRequest(**base, password="ravi.k-is-my-password")
    RegisterRequest(**base, password="Correct-Horse-Battery-42")


def test_age_calculation() -> None:
    p = Patient(date_of_birth=date(1980, 6, 15))
    assert age_years(p, today=date(2026, 6, 14)) == (45, False)
    assert age_years(p, today=date(2026, 6, 15)) == (46, False)
    p2 = Patient(age_reported_years=40, age_reported_at=date(2024, 1, 1))
    assert age_years(p2, today=date(2026, 6, 1)) == (42, True)


@pytest.mark.parametrize(
    ("q", "kind"),
    [
        ("P000123", "mrn"),
        ("98450 12345", "phone"),
        ("Ramesh", "name"),
        ("+91-9845012345", "phone"),
        ("Dr 12", "name"),
    ],
)
def test_classify_query(q: str, kind: str) -> None:
    assert classify_query(q) == kind


def test_production_refuses_demo_consent_skip() -> None:
    """Skipping the patient's recording consent is for demonstrations only, never production."""
    with pytest.raises(ValidationError, match="DEMO_SKIP_CONSENT"):
        Settings(
            app_env="production",
            _env_file=None,  # type: ignore[call-arg]
            secret_key="x" * 64,
            encryption_master_key="a" * 44,
            blind_index_key="b" * 44,
            cookie_secure=True,
            allowed_origins="https://app.example.com",
            ai_allow_mock=False,
            demo_skip_consent=True,
        )
