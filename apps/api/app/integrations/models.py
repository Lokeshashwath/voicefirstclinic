"""EHR integration tables (ADR-0007): connections, mappings, the sync outbox and its logs, staged records."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin, utcnow
from app.core.model_helpers import TenantMixin, UUIDPrimaryKey, enum_check

CONNECTOR_TYPES = ("fhir_r4", "rest", "webhook", "hl7v2", "custom")
AUTH_TYPES = (
    "none",
    "basic",
    "bearer",
    "oauth2_client_credentials",
    "smart_backend_services",
    "smart_app_launch",
    "mtls",
    "hmac",
)
CONNECTION_STATUSES = ("draft", "active", "paused", "error")
JOB_STATUSES = ("pending", "in_progress", "succeeded", "failed_retryable", "failed_permanent", "cancelled")
RECORD_STATUSES = ("staged", "linked", "rejected")


class EhrConnection(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    __tablename__ = "ehr_connections"
    __table_args__ = (
        enum_check("connector_type", CONNECTOR_TYPES),
        enum_check("auth_type", AUTH_TYPES),
        enum_check("status", CONNECTION_STATUSES),
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    connector_type: Mapped[str] = mapped_column(String(20), nullable=False)
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    auth_type: Mapped[str] = mapped_column(String(30), nullable=False, server_default="none")
    # Encrypted JSON (AES-256-GCM, bound to the connection id). Never returned by the API or logged.
    credentials_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    # Connector-specific, non-secret settings (e.g. REST endpoint templates).
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    capabilities: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    # Per document type: "manual" | "auto_on_approval".
    sync_policy: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="draft")
    status_reason: Mapped[str | None] = mapped_column(String(300))
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_test_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))


class EhrFieldMapping(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    __tablename__ = "ehr_field_mappings"
    __table_args__ = (enum_check("direction", ("inbound", "outbound")),)

    connection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("ehr_connections.id", ondelete="CASCADE")
    )
    resource_type: Mapped[str] = mapped_column(String(40), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)
    canonical_path: Mapped[str] = mapped_column(String(200), nullable=False)
    external_path: Mapped[str] = mapped_column(String(200), nullable=False)
    transform: Mapped[str | None] = mapped_column(String(40))
    transform_params: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    required: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")


class SynchronizationJob(UUIDPrimaryKey, TenantMixin, Base):
    """The transactional outbox. Written in the approval transaction; delivered by the sync worker."""

    __tablename__ = "synchronization_jobs"
    __table_args__ = (
        enum_check("status", JOB_STATUSES),
        enum_check("direction", ("outbound", "inbound")),
        UniqueConstraint("idempotency_key", name="uq_synchronization_jobs_idempotency_key"),
        Index("ix_synchronization_jobs_due", "status", "next_attempt_at"),
        Index("ix_synchronization_jobs_local", "organization_id", "local_resource_type", "local_resource_id"),
    )

    connection_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ehr_connections.id"), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), nullable=False, server_default="outbound")
    operation: Mapped[str] = mapped_column(String(10), nullable=False, server_default="create")
    local_resource_type: Mapped[str] = mapped_column(String(30), nullable=False)
    local_resource_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    local_version: Mapped[int] = mapped_column(Integer, nullable=False)
    external_resource_type: Mapped[str | None] = mapped_column(String(40))
    # "{connection}:{type}:{id}:v{version}": unique here and sent to the EHR as a conditional identifier.
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="10")
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    external_id: Mapped[str | None] = mapped_column(String(300))
    last_error_code: Mapped[str | None] = mapped_column(String(40))
    last_error_message: Mapped[str | None] = mapped_column(
        String(500)
    )  # sanitized: no PHI, no response bodies
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=text("now()")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SynchronizationLog(UUIDPrimaryKey, TenantMixin, Base):
    __tablename__ = "synchronization_logs"

    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("synchronization_jobs.id", ondelete="CASCADE"))
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    request_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False
    )  # method, resource type: no PHI
    response_status: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(40))
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=text("now()")
    )


class ExternalRecord(UUIDPrimaryKey, TenantMixin, Base):
    """Inbound data, staged. It reaches clinical tables only through an authorized link/import action."""

    __tablename__ = "external_records"
    __table_args__ = (
        enum_check("status", RECORD_STATUSES),
        UniqueConstraint(
            "connection_id",
            "resource_type",
            "external_id",
            "payload_sha256",
            name="uq_external_records_version",
        ),
    )

    connection_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ehr_connections.id"), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(40), nullable=False)
    external_id: Mapped[str] = mapped_column(String(300), nullable=False)
    patient_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("patients.id"))
    payload_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)  # canonical JSON, encrypted
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)  # e.g. "Patient · MRN H-1042" (no clinical values)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="staged")
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
