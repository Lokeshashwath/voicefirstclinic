"""Medicine catalogue: global reference rows (organization_id NULL) plus organization-local entries."""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, ForeignKey, Index, String, Text, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin
from app.core.model_helpers import UUIDPrimaryKey


class Medicine(UUIDPrimaryKey, TimestampMixin, Base):
    """One product line: a generic (optionally a brand) at one strength and dosage form.

    Global rows are loaded by the catalogue seeder with the owner role; the app role can only read them
    and can write rows for its own organization (row-level security, see migration 0004).
    """

    __tablename__ = "medicine_catalogue"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "generic_name",
            "brand_name",
            "strength",
            "dosage_form",
            name="uq_medicine_catalogue_product",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_medicine_catalogue_search_trgm",
            "search_text",
            postgresql_using="gin",
            postgresql_ops={"search_text": "gin_trgm_ops"},
        ),
    )

    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    generic_name: Mapped[str] = mapped_column(String(200), nullable=False)
    brand_name: Mapped[str | None] = mapped_column(String(200))
    manufacturer: Mapped[str | None] = mapped_column(String(200))
    strength: Mapped[str | None] = mapped_column(String(80))
    dosage_form: Mapped[str] = mapped_column(String(40), nullable=False)
    route: Mapped[str] = mapped_column(String(40), nullable=False)
    # Pharmacological class used for allergy class matching (e.g. "penicillin", "nsaid").
    drug_class: Mapped[str | None] = mapped_column(String(80))
    atc_code: Mapped[str | None] = mapped_column(String(10))
    regulatory_schedule: Mapped[str | None] = mapped_column(String(20))
    synonyms: Mapped[list[str]] = mapped_column(
        ARRAY(String(120)), nullable=False, default=list, server_default="{}"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    # "dev_sample" (unverified development data), "org_local", or a licensed source name.
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    source_version: Mapped[str | None] = mapped_column(String(40))
    # Lower-cased generic + brand + synonyms, maintained by the service; GIN trigram indexed.
    search_text: Mapped[str] = mapped_column(Text, nullable=False)


def build_search_text(generic_name: str, brand_name: str | None, synonyms: list[str]) -> str:
    return " ".join(p.lower() for p in [generic_name, brand_name or "", *synonyms] if p).strip()
