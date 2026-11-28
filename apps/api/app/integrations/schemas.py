from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.integrations.canonical import ResourceKind
from app.integrations.connectors.base import Capabilities, ConnectionTestResult

ConnectorType = Literal["fhir_r4", "rest", "webhook", "hl7v2"]
AuthType = Literal[
    "none",
    "basic",
    "bearer",
    "oauth2_client_credentials",
    "smart_backend_services",
    "smart_app_launch",
    "hmac",
]
SyncMode = Literal["manual", "auto_on_approval"]
DocTypeName = Literal["clinical_note", "prescription", "discharge_summary"]


def check_url(v: str) -> str:
    v = v.strip()
    if not (v.startswith("https://") or v.startswith("http://") or v.startswith("mllp://")):
        raise ValueError("The address must start with https:// (http:// only for test servers) or mllp://")
    if "@" in v.split("//", 1)[1].split("/", 1)[0]:
        raise ValueError("Put credentials in the authentication settings, not in the address")
    return v.rstrip("/")


DEFAULT_INCLUDE: tuple[ResourceKind, ...] = ("allergies", "conditions", "medications")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConnectionCreate(Strict):
    name: str = Field(min_length=2, max_length=120)
    connector_type: ConnectorType
    base_url: str = Field(min_length=8, max_length=500)
    auth_type: AuthType = "none"
    credentials: dict[str, Any] | None = None  # write-only: never returned
    settings: dict[str, Any] = Field(default_factory=dict)
    sync_policy: dict[DocTypeName, SyncMode] = Field(default_factory=dict)

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str) -> str:
        return check_url(v)


class ConnectionUpdate(Strict):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    base_url: str | None = Field(default=None, min_length=8, max_length=500)
    auth_type: AuthType | None = None
    credentials: dict[str, Any] | None = None
    settings: dict[str, Any] | None = None
    sync_policy: dict[DocTypeName, SyncMode] | None = None

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        return check_url(v) if v is not None else None


class JobCounts(BaseModel):
    queued: int = 0
    failed: int = 0
    succeeded_24h: int = 0
    succeeded_7d: int = 0
    action_needed: int = 0


class ConnectionOut(BaseModel):
    id: uuid.UUID
    name: str
    connector_type: str
    base_url: str
    auth_type: str
    has_credentials: bool
    settings: dict[str, Any]
    capabilities: Capabilities
    sync_policy: dict[str, str]
    status: str
    status_reason: str | None
    last_tested_at: datetime | None
    last_test_result: ConnectionTestResult | None
    counts: JobCounts
    inbound_url: str | None = None  # webhooks: where the hospital posts
    created_at: datetime
    updated_at: datetime


class TestOut(BaseModel):
    result: ConnectionTestResult
    capabilities: Capabilities | None
    connection: ConnectionOut


class SyncRequest(Strict):
    resource_type: DocTypeName
    resource_id: uuid.UUID


class JobOut(BaseModel):
    id: uuid.UUID
    connection_id: uuid.UUID
    connection_name: str
    direction: str
    operation: str
    local_resource_type: str
    local_resource_id: uuid.UUID
    local_version: int
    external_resource_type: str | None
    external_id: str | None
    status: str
    attempt_count: int
    max_attempts: int
    next_attempt_at: datetime | None
    last_error_code: str | None
    last_error_message: str | None
    action_hint: str | None
    created_at: datetime
    completed_at: datetime | None


class JobLogOut(BaseModel):
    attempt: int
    outcome: str
    response_status: int | None
    error_code: str | None
    duration_ms: int
    request_summary: dict[str, Any]
    created_at: datetime


class JobDetail(JobOut):
    logs: list[JobLogOut]


class SyncStatusOut(BaseModel):
    """For the badge on an approved document."""

    resource_type: str
    resource_id: uuid.UUID
    jobs: list[JobOut]
    integrated: bool


class EhrPatientSearch(Strict):
    identifier_system: str | None = Field(default=None, max_length=200)
    identifier_value: str | None = Field(default=None, max_length=200)
    given_name: str | None = Field(default=None, max_length=100)
    family_name: str | None = Field(default=None, max_length=100)
    birth_date: date | None = None


class LocalMatch(BaseModel):
    patient_id: uuid.UUID
    mrn: str
    full_name: str
    score: int
    reasons: list[str]


class EhrPatientOut(BaseModel):
    external_id: str | None
    given_name: str
    family_name: str | None
    birth_date: date | None
    gender: str
    identifiers: list[dict[str, str]]
    linked_patient_id: uuid.UUID | None
    local_matches: list[LocalMatch]


class StageRequest(Strict):
    external_patient_id: str = Field(min_length=1, max_length=64)
    include: list[ResourceKind] = Field(default_factory=lambda: list(DEFAULT_INCLUDE))


class StagedRecordOut(BaseModel):
    id: uuid.UUID
    connection_id: uuid.UUID
    connection_name: str
    resource_type: str
    external_id: str
    summary: str | None
    status: str
    patient_id: uuid.UUID | None
    payload: dict[str, Any]  # canonical JSON, labelled with its source
    fetched_at: datetime
    reviewed_at: datetime | None


class StageOut(BaseModel):
    patient_record: StagedRecordOut
    records: list[StagedRecordOut]
    rejected: int
    local_matches: list[LocalMatch]


class LinkRequest(Strict):
    """Review of a staged patient: link to an existing patient, or create a new one (never automatic)."""

    action: Literal["link", "create"]
    patient_id: uuid.UUID | None = None
    confirm_not_duplicate: bool = False
    import_record_ids: list[uuid.UUID] = Field(default_factory=list)  # staged facts to add to the record


class LinkOut(BaseModel):
    patient_id: uuid.UUID
    imported: int
    already_present: int


class RejectRecords(Strict):
    record_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class MappingIn(Strict):
    resource_type: str = Field(min_length=1, max_length=40)
    direction: Literal["inbound", "outbound"]
    canonical_path: str = Field(min_length=1, max_length=200)
    external_path: str = Field(min_length=1, max_length=200)
    transform: str | None = Field(default=None, max_length=40)
    transform_params: dict[str, Any] = Field(default_factory=dict)
    required: bool = False


class MappingOut(MappingIn):
    id: uuid.UUID
    version: int
    is_active: bool


class MappingSet(Strict):
    mappings: list[MappingIn] = Field(max_length=200)


class DryRunIn(Strict):
    resource_type: str
    direction: Literal["inbound", "outbound"]
    sample: dict[str, Any]
    mappings: list[MappingIn] | None = None  # omitted: the connection's active mappings


class DryRunOut(BaseModel):
    ok: bool
    output: dict[str, Any]
    errors: list[str]
