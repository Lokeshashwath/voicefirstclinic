"""FHIR connector contract against a real HAPI FHIR R4 server (opt-in).

    docker compose -f infra/compose/docker-compose.test-ehr.yml up -d hapi-fhir
    python infra/scripts/seed_test_ehr.py
    HAPI_FHIR_URL=http://127.0.0.1:8096/fhir uv run pytest tests/integration/test_hapi_contract.py

Skipped when HAPI_FHIR_URL is not set. Only synthetic data is written.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

import pytest

from app.integrations.canonical import (
    CanonicalClinicalDocument,
    CanonicalPatient,
    CanonicalPractitioner,
    CanonicalSection,
    PatientQuery,
)
from app.integrations.connectors.base import ConnectionContext
from app.integrations.connectors.fhir import FhirR4Connector

HAPI = os.environ.get("HAPI_FHIR_URL")
pytestmark = pytest.mark.skipif(not HAPI, reason="set HAPI_FHIR_URL to run the HAPI contract test")


def _connector() -> FhirR4Connector:
    assert HAPI
    return FhirR4Connector(
        ConnectionContext(
            connection_id=uuid.uuid4(), organization_id=uuid.uuid4(), base_url=HAPI, auth_type="none"
        )
    )


async def test_hapi_discovery_search_and_exactly_once_push() -> None:
    conn = _connector()
    result = await conn.test_connection()
    assert result.ok and result.version and result.version.startswith("4.0")
    conn.ctx.capabilities = await conn.discover_capabilities()
    assert conn.ctx.capabilities.inbound_patients and conn.ctx.capabilities.outbound_documents

    found = await conn.search_patients(PatientQuery(family_name="Synthetic"))
    assert found, "run infra/scripts/seed_test_ehr.py first"
    ext = found[0].external_id
    assert ext
    bundle = await conn.fetch_patient_bundle(ext, {"allergies", "conditions", "medications"})
    assert bundle.patient.given_name == "Meera" and bundle.allergies and bundle.conditions

    now = datetime.now(UTC)
    doc = CanonicalClinicalDocument(
        doc_type="clinical_note",
        local_id=str(uuid.uuid4()),
        version=1,
        title="Consultation note (contract test)",
        status="approved",
        patient=CanonicalPatient(given_name="Meera", family_name="Synthetic"),
        patient_local_id=str(uuid.uuid4()),
        author=CanonicalPractitioner(name="Dr Contract Test", registration_number="SYN-0001"),
        approved_at=now,
        created_at=now,
        sections=[
            CanonicalSection(key="assessment", title="Assessment", lines=["Synthetic contract-test note."])
        ],
        pdf=b"%PDF-1.4 synthetic",
    )
    key = f"contract:{doc.local_id}:v1"
    first = await conn.push_document(doc, key, ext)
    again = await conn.push_document(doc, key, ext)
    assert first.status == "created" and again.status == "already_exists"
    assert first.external_id == again.external_id
