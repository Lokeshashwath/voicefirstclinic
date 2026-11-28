from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin
from app.core.model_helpers import SoftDeleteMixin, TenantMixin, UUIDPrimaryKey, enum_check

USER_STATUSES = ("pending_verification", "invited", "active", "disabled")


class User(UUIDPrimaryKey, TimestampMixin, SoftDeleteMixin, Base):
    """Identity layer (not RLS-scoped). ``organization_id`` is NULL only for platform super admins."""

    __tablename__ = "users"
    __table_args__ = (enum_check("status", USER_STATUSES),)

    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    email: Mapped[str] = mapped_column(CITEXT, nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    phone_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    phone_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    preferred_language: Mapped[str] = mapped_column(String(16), nullable=False, server_default="en")
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default="pending_verification")
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    mfa_secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    # Phase 6.3: HMAC hashes of unused one-time recovery codes; the last TOTP step used (no replay).
    mfa_recovery_hashes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    mfa_last_step: Mapped[int | None] = mapped_column(BigInteger)


class Permission(UUIDPrimaryKey, Base):
    __tablename__ = "permissions"

    key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False, server_default="")


class Role(UUIDPrimaryKey, TimestampMixin, Base):
    """System roles have organization_id NULL; organizations may add custom roles (Phase 6)."""

    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint("organization_id", "key", name="uq_roles_org_key"),
        Index("uq_roles_system_key", "key", unique=True, postgresql_where=text("organization_id IS NULL")),
    )

    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class RolePermission(Base):
    __tablename__ = "role_permissions"

    role_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True
    )


class UserRole(UUIDPrimaryKey, Base):
    __tablename__ = "user_roles"
    __table_args__ = (
        Index(
            "uq_user_roles_no_dept",
            "user_id",
            "role_id",
            unique=True,
            postgresql_where=text("department_id IS NULL"),
        ),
        Index(
            "uq_user_roles_dept",
            "user_id",
            "role_id",
            "department_id",
            unique=True,
            postgresql_where=text("department_id IS NOT NULL"),
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("roles.id", ondelete="CASCADE"), nullable=False
    )
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id"))


class Doctor(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    """Clinical profile of a user with the doctor role (RLS-scoped)."""

    __tablename__ = "doctors"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    registration_number: Mapped[str | None] = mapped_column(String(64))
    registration_council: Mapped[str | None] = mapped_column(String(200))
    specialization: Mapped[str | None] = mapped_column(String(200))
    qualifications: Mapped[str | None] = mapped_column(String(300))
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id"))
    languages_spoken: Mapped[list[str]] = mapped_column(
        ARRAY(String(16)), nullable=False, server_default=text("'{}'")
    )
    signature_storage_key: Mapped[str | None] = mapped_column(String(500))
    # Envelope-encrypted signature image (ADR-0012): the data key wrapped by the master key.
    signature_wrapped_key: Mapped[bytes | None] = mapped_column(LargeBinary)
    signature_mime: Mapped[str | None] = mapped_column(String(40))
