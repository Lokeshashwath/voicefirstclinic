from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.core.config import get_settings
from app.core.languages import Language

# Small built-in deny-list; a breached-password service can be added behind the same check.
COMMON_PASSWORDS = frozenset(
    {
        "password1234",
        "123456789012",
        "qwertyuiop12",
        "letmein12345",
        "welcome12345",
        "doctor123456",
        "hospital1234",
        "admin1234567",
        "password@123",
        "iloveyou1234",
        "passwordpassword",
    }
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def validate_password_strength(password: str, email: str | None = None) -> str:
    settings = get_settings()
    if len(password) < settings.password_min_length:
        raise ValueError(f"Password must be at least {settings.password_min_length} characters")
    if len(password) > 128:
        raise ValueError("Password must be at most 128 characters")
    if password.lower() in COMMON_PASSWORDS:
        raise ValueError("This password is too common")
    if email and email.split("@")[0].lower() in password.lower() and len(email.split("@")[0]) >= 4:
        raise ValueError("Password must not contain your email name")
    return password


class RegisterRequest(StrictModel):
    full_name: str = Field(min_length=2, max_length=200)
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    organization_name: str = Field(min_length=2, max_length=200)
    organization_type: Literal["individual", "clinic"] = "individual"
    preferred_language: Language = "en"
    registration_number: str | None = Field(default=None, max_length=64)
    specialization: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _strong(self) -> RegisterRequest:
        validate_password_strength(self.password, str(self.email))
        return self


class MessageResponse(BaseModel):
    message: str


class TokenRequest(StrictModel):
    token: str = Field(min_length=10, max_length=200)


class EmailRequest(StrictModel):
    email: EmailStr


class LoginRequest(StrictModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class ResetPasswordRequest(StrictModel):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def _strong(self) -> ResetPasswordRequest:
        validate_password_strength(self.new_password)
        return self


class AcceptInviteRequest(StrictModel):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(min_length=1, max_length=128)
    full_name: str | None = Field(default=None, min_length=2, max_length=200)

    @model_validator(mode="after")
    def _strong(self) -> AcceptInviteRequest:
        validate_password_strength(self.password)
        return self


class OrganizationSummary(BaseModel):
    id: uuid.UUID
    name: str
    org_type: str
    operating_mode: str
    default_language: str


class MeResponse(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    preferred_language: str
    status: str
    roles: list[str]
    permissions: list[str]
    organization: OrganizationSummary | None
    mfa_enabled: bool = False


class MfaChallengeResponse(BaseModel):
    mfa_required: Literal[True] = True
    challenge: str


class MfaLoginRequest(StrictModel):
    challenge: str = Field(min_length=20, max_length=100)
    code: str = Field(min_length=6, max_length=20)


class MfaCodeRequest(StrictModel):
    code: str = Field(min_length=6, max_length=20)


class MfaDisableRequest(StrictModel):
    password: str = Field(min_length=1, max_length=128)
    code: str = Field(min_length=6, max_length=20)


class MfaSetupResponse(BaseModel):
    secret: str
    otpauth_uri: str


class MfaCodesResponse(BaseModel):
    recovery_codes: list[str]


class MfaStatus(BaseModel):
    enabled: bool
    recovery_codes_left: int
    required_by_organization: bool
    step_up_valid_until: datetime | None


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: MeResponse
