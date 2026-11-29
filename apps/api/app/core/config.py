"""Typed application settings with per-environment validation.

Production refuses to start with insecure defaults or development-only AI mocks.
AI provider routing keys (AI_<CAP>_PROVIDER__<override>) are dynamic and parsed by
``app.ai.registry`` directly from the environment.
"""

from __future__ import annotations

import base64
import binascii
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.languages import LANGUAGE_CODES

AppEnv = Literal["development", "test", "staging", "production"]

_INSECURE_SECRETS = {"", "dev-only-change-me", "change-me"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_env: AppEnv = "development"
    app_name: str = "AI Clinical Copilot"
    app_base_url: str = "http://localhost:8090"
    log_level: str = "INFO"
    expose_api_docs: bool = True
    allowed_origins: str = "http://localhost:8090"
    cookie_secure: bool = False

    # Secrets
    secret_key: str = "dev-only-change-me"
    encryption_master_key: str = ""
    # Key rotation (docs/runbooks/key-rotation.md): the current key's id (1-255) and earlier keys still
    # needed until `python -m app.cli.rotate_encryption_key` re-encrypted everything: "id:base64,id:base64".
    encryption_key_id: int = Field(default=1, ge=1, le=255)
    encryption_previous_keys: str = ""
    # JWT verification keys kept during a signing-key rotation (comma-separated public key files).
    jwt_previous_public_key_files: str = ""
    blind_index_key: str = ""
    jwt_private_key_file: Path = Path("./secrets/jwt_ed25519_private.pem")
    jwt_public_key_file: Path = Path("./secrets/jwt_ed25519_public.pem")
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_days: int = 14

    # Infrastructure
    database_url: str = "postgresql+asyncpg://app_user:app_dev_pw@127.0.0.1:5442/clinicalcopilot"
    database_owner_url: str = "postgresql+asyncpg://app_owner:owner_dev_pw@127.0.0.1:5442/clinicalcopilot"
    db_pool_size: int = 10
    redis_url: str = "redis://:redis_dev_pw@127.0.0.1:6389/0"

    # Email
    email_backend: Literal["smtp", "memory", "console"] = "smtp"
    smtp_host: str = "127.0.0.1"
    smtp_port: int = 1035
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = False
    smtp_from: str = "AI Clinical Copilot <no-reply@clinicalcopilot.local>"

    # Object storage (ADR-0012): s3 (MinIO/AWS/compatible) or memory (tests)
    storage_backend: Literal["s3", "memory"] = "s3"
    s3_endpoint: str = "http://127.0.0.1:9010"
    s3_bucket: str = "clinical-copilot"
    s3_access_key: str = "minio_dev"
    s3_secret_key: str = "minio_dev_secret"
    s3_region: str = "us-east-1"

    # Background jobs: celery (worker process) or inline (in-process task; tests/single-process dev)
    job_runner: Literal["celery", "inline"] = "celery"
    # EHR sync worker: with JOB_RUNNER=inline the API polls the outbox itself; with Celery, beat does.
    sync_worker_inline: bool = True
    # Billing (Phase 6.1): the plan a new organization starts on, and its trial length (0 = no trial).
    signup_plan: str = "clinic"
    # Phase 6.3: approving or signing needs a second factor proven within this window (if the user has MFA).
    step_up_window_minutes: int = Field(default=10, ge=1, le=240)
    # Phase 6.4: providers an organization may choose, as "capability:provider" pairs that passed the
    # evaluation (Sarvam ADR-0013, Anthropic ADR-0015). Mock is allowed only where mocks are.
    ai_override_approved: str = (
        "asr:sarvam,mt:sarvam,tts:sarvam,langid:sarvam,llm:anthropic,extraction:anthropic"
    )
    # /metrics: answered on loopback/private networks, or with this bearer token (Prometheus scrapes).
    metrics_token: str = ""
    # Upload scanning (Phase 6.3): clamav in staging/production; none only for development.
    upload_scanner: Literal["none", "clamav"] = "none"
    clamav_host: str = "127.0.0.1"
    clamav_port: int = 3310
    clamav_timeout_s: float = 20.0
    trial_days: int = Field(default=30, ge=0, le=365)
    sync_poll_interval_s: float = Field(default=5.0, ge=0.5, le=300)

    # Product
    supported_languages: str = ",".join(LANGUAGE_CODES)
    ai_allow_mock: bool = True
    # Demo only: never ask for the patient's recording consent (synthetic patients). Refused in production.
    demo_skip_consent: bool = False
    # Second MT call (target -> source) used to estimate translation confidence. Doubles MT cost.
    translation_back_translation: bool = True
    # Natural speech into clean text (tidy.py): fillers and stumbles removed in the background, checked in
    # code, the original always kept. Uses the LLM capability; lines without fillers or repeats make no call.
    transcript_tidy: bool = True
    # Licensed drug-interaction source (Phase 4). "none" = the check reports itself unavailable.
    drug_knowledge_provider: Literal["none"] = "none"

    # Security policy
    login_max_failures: int = 5
    # Per-IP request limits on auth endpoints (raise only for automated end-to-end test servers).
    rate_limit_register_per_hour: int = 5
    rate_limit_login_per_minute: int = 10
    rate_limit_auth_strict_per_minute: int = 5
    email_token_ttl_minutes: int = 60 * 24
    password_reset_ttl_minutes: int = 30
    invite_ttl_hours: int = 72
    password_min_length: int = Field(default=12, ge=8)

    @field_validator("log_level")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def languages(self) -> list[str]:
        return [lang.strip() for lang in self.supported_languages.split(",") if lang.strip()]

    @staticmethod
    def _decode_key(value: str, name: str) -> bytes:
        try:
            raw = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"{name} must be base64") from exc
        if len(raw) != 32:
            raise ValueError(f"{name} must decode to exactly 32 bytes")
        return raw

    @property
    def master_key_bytes(self) -> bytes:
        return self._decode_key(self.encryption_master_key, "ENCRYPTION_MASTER_KEY")

    @property
    def blind_index_key_bytes(self) -> bytes:
        return self._decode_key(self.blind_index_key, "BLIND_INDEX_KEY")

    @model_validator(mode="after")
    def _validate_environment(self) -> Settings:
        problems: list[str] = []
        for name, value in (
            ("ENCRYPTION_MASTER_KEY", self.encryption_master_key),
            ("BLIND_INDEX_KEY", self.blind_index_key),
        ):
            try:
                self._decode_key(value, name)
            except ValueError:
                problems.append(
                    f"{name} must be 32 random bytes, base64-encoded (run infra/scripts/dev-setup.sh, or: "
                    'python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())")'
                )
        if self.app_env in ("staging", "production"):
            if self.secret_key in _INSECURE_SECRETS or len(self.secret_key) < 32:
                problems.append("SECRET_KEY must be a strong random value")
            if not self.cookie_secure:
                problems.append("COOKIE_SECURE must be true")
            if any(o == "*" or o.startswith("http://") for o in self.origins):
                problems.append("ALLOWED_ORIGINS must be explicit https origins")
        if self.is_production:
            if self.ai_allow_mock:
                problems.append("AI_ALLOW_MOCK must be false in production")
            if self.demo_skip_consent:
                problems.append("DEMO_SKIP_CONSENT must be false in production (recording needs consent)")
            if self.email_backend != "smtp":
                problems.append("EMAIL_BACKEND must be smtp in production")
            if self.upload_scanner != "clamav":
                problems.append("UPLOAD_SCANNER must be clamav in production")
        if problems:
            raise ValueError("Invalid configuration for APP_ENV=" + self.app_env + ": " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
