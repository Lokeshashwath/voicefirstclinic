"""Connector protocol, errors, results and registry (INTEGRATION_GUIDE.md section 3)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal, Protocol

import httpx
from pydantic import BaseModel, Field

from app.integrations.canonical import (
    CanonicalClinicalDocument,
    CanonicalPatient,
    CanonicalPatientBundle,
    PatientQuery,
    ResourceKind,
)

ErrorKind = Literal["transient", "rate_limited", "auth", "validation", "unsupported", "conflict", "not_found"]
RETRYABLE: frozenset[ErrorKind] = frozenset(("transient", "rate_limited"))


class ConnectorError(Exception):
    """A sanitized failure: ``message`` never contains PHI or a raw response body."""

    def __init__(self, kind: ErrorKind, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.kind: ErrorKind = kind
        self.message = message[:300]
        self.status_code = status_code

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE


def classify_status(status: int) -> ErrorKind:
    if status in (401, 403):
        return "auth"
    if status == 404 or status == 410:
        return "not_found"
    if status in (409, 412):
        return "conflict"
    if status == 429:
        return "rate_limited"
    if status in (405, 501):
        return "unsupported"
    if status >= 500 or status == 408:
        return "transient"
    return "validation"


def error_for_response(response: httpx.Response, action: str) -> ConnectorError:
    kind = classify_status(response.status_code)
    return ConnectorError(
        kind, f"{action} failed: HTTP {response.status_code} ({kind})", status_code=response.status_code
    )


class ConnectionTestResult(BaseModel):
    ok: bool
    reachable: bool
    authenticated: bool
    version: str | None = None
    software: str | None = None
    message: str
    latency_ms: int = 0


class Capabilities(BaseModel):
    """What the remote system supports. Operations not listed are disabled, never attempted."""

    resources: dict[str, list[str]] = Field(
        default_factory=dict
    )  # type -> interactions (read, search-type, create...)
    conditional_create: list[str] = Field(default_factory=list)  # resource types accepting If-None-Exist
    operations: list[str] = Field(default_factory=list)  # e.g. "Patient/$match"
    document_bundle: bool = False  # accepts a Bundle of type "document" (Composition)
    inbound_patients: bool = False
    outbound_documents: bool = False
    discovered_at: str | None = None

    def supports(self, resource: str, interaction: str) -> bool:
        return interaction in self.resources.get(resource, [])


class PushResult(BaseModel):
    status: Literal["created", "updated", "already_exists"]
    external_id: str
    external_resource_type: str
    raw_status_code: int | None = None
    requests: int = 1


@dataclass
class ConnectionContext:
    """Everything a connector needs. ``credentials`` are decrypted only in memory, for the call."""

    connection_id: uuid.UUID
    organization_id: uuid.UUID
    base_url: str
    auth_type: str
    credentials: dict[str, Any] = field(default_factory=dict, repr=False)
    settings: dict[str, Any] = field(default_factory=dict)
    capabilities: Capabilities = field(default_factory=Capabilities)
    transport: httpx.AsyncBaseTransport | None = field(default=None, repr=False)  # tests: in-process servers
    timeout_s: float = 15.0


class Connector(Protocol):
    connector_type: ClassVar[str]

    async def test_connection(self) -> ConnectionTestResult: ...

    async def discover_capabilities(self) -> Capabilities: ...

    async def search_patients(self, query: PatientQuery) -> list[CanonicalPatient]: ...

    async def fetch_patient_bundle(
        self, external_patient_id: str, include: set[ResourceKind]
    ) -> CanonicalPatientBundle: ...

    async def push_document(
        self, doc: CanonicalClinicalDocument, idempotency_key: str, patient_external_id: str | None
    ) -> PushResult: ...


ConnectorFactory = Callable[[ConnectionContext], Connector]
_REGISTRY: dict[str, ConnectorFactory] = {}


def register_connector(connector_type: str) -> Callable[[ConnectorFactory], ConnectorFactory]:
    """``@register_connector("fhir_r4")`` or ``("custom:<name>")`` for a custom connector."""

    def register(factory: ConnectorFactory) -> ConnectorFactory:
        _REGISTRY[connector_type] = factory
        return factory

    return register


def load_connectors() -> None:
    import app.integrations.connectors.fhir
    import app.integrations.connectors.hl7v2
    import app.integrations.connectors.rest
    import app.integrations.connectors.webhook  # noqa: F401


def connector_for(connector_type: str, ctx: ConnectionContext) -> Connector:
    load_connectors()
    factory = _REGISTRY.get(connector_type)
    if factory is None:
        raise ConnectorError("unsupported", f"No connector is registered for type {connector_type!r}")
    return factory(ctx)


def registered_types() -> list[str]:
    load_connectors()
    return sorted(_REGISTRY)


class InboundUnsupported(ConnectorError):
    def __init__(self, what: str) -> None:
        super().__init__("unsupported", f"This connection does not support {what}.")
