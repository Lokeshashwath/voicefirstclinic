"""A sample proprietary hospital REST API (synthetic data) for the declarative REST connector.

Also runs as a container in the test-EHR compose stack: ``uvicorn tests.fakes.hospital_api:app``.
Documents are idempotent on the ``Idempotency-Key`` header: a replay returns the original id with 200.
"""

from __future__ import annotations

import itertools
import os
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse


@dataclass
class HospitalState:
    patients: dict[str, dict[str, Any]] = field(default_factory=dict)
    allergies: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    documents: dict[str, dict[str, Any]] = field(default_factory=dict)
    by_key: dict[str, str] = field(default_factory=dict)
    api_key: str | None = None
    down: bool = False
    _ids: itertools.count[int] = field(default_factory=lambda: itertools.count(1))


def seed(state: HospitalState) -> None:
    state.patients["P-77"] = {
        "patient_no": "P-77",
        "full_name": "Arun Synthetic",
        "dob": "12/06/1979",
        "sex": "M",
        "mobile": None,
    }
    state.allergies["P-77"] = [
        {"id": "AL-1", "allergen": "Sulfonamides", "severity_code": "SEV", "note": "Rash"},
        {"id": "AL-2", "allergen": "", "severity_code": "MOD"},  # malformed: no allergen
    ]


def build_hospital_app(state: HospitalState) -> FastAPI:
    app = FastAPI(title="Mock Hospital API (synthetic)")

    @app.middleware("http")
    async def gate(request: Request, call_next: Any) -> Any:
        if state.down:
            return JSONResponse({"error": "maintenance"}, status_code=503)
        if state.api_key and request.headers.get("authorization") != f"Bearer {state.api_key}":
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/patients")
    async def search(mrn: str | None = None, name: str | None = None) -> dict[str, Any]:
        rows = list(state.patients.values())
        if mrn:
            rows = [p for p in rows if p["patient_no"] == mrn]
        if name:
            rows = [p for p in rows if name.lower() in p["full_name"].lower()]
        return {"items": rows, "count": len(rows)}

    @app.get("/patients/{patient_no}")
    async def get_patient(patient_no: str) -> Any:
        p = state.patients.get(patient_no)
        return p if p else JSONResponse({"error": "not found"}, status_code=404)

    @app.get("/patients/{patient_no}/allergies")
    async def allergies(patient_no: str) -> dict[str, Any]:
        return {"items": state.allergies.get(patient_no, [])}

    @app.post("/documents")
    async def create_document(request: Request, idempotency_key: str | None = Header(default=None)) -> Any:
        body = await request.json()
        if not isinstance(body, dict) or not body.get("patient_no") or not body.get("title"):
            return JSONResponse({"error": "patient_no and title are required"}, status_code=422)
        if body["patient_no"] not in state.patients:
            return JSONResponse({"error": "unknown patient"}, status_code=404)
        if idempotency_key and idempotency_key in state.by_key:
            return JSONResponse({"id": state.by_key[idempotency_key]}, status_code=200)
        doc_id = f"DOC-{next(state._ids)}"
        state.documents[doc_id] = body
        if idempotency_key:
            state.by_key[idempotency_key] = doc_id
        return JSONResponse({"id": doc_id}, status_code=201)

    return app


_state = HospitalState(api_key=os.environ.get("HOSPITAL_API_KEY") or None)
seed(_state)
app = build_hospital_app(_state)

# Declarative configuration for this API (used by tests and the E2E setup).
ENDPOINTS: dict[str, Any] = {
    "test": {"method": "GET", "path": "/health"},
    "search_patients": {
        "method": "GET",
        "path": "/patients",
        "query": {"mrn": "{identifier_value}", "name": "{family_name}"},
        "results_path": "items",
    },
    "get_patient": {"method": "GET", "path": "/patients/{external_id}"},
    "list_allergies": {"method": "GET", "path": "/patients/{external_id}/allergies", "results_path": "items"},
    "push_document": {"method": "POST", "path": "/documents", "id_path": "id"},
}
MAPPINGS: list[dict[str, Any]] = [
    {"resource_type": "patient", "direction": "inbound", "canonical_path": "external_id", "external_path": "patient_no", "required": True},
    {"resource_type": "patient", "direction": "inbound", "canonical_path": "given_name", "external_path": "full_name", "transform": "split_name", "transform_params": {"part": "given"}, "required": True},
    {"resource_type": "patient", "direction": "inbound", "canonical_path": "family_name", "external_path": "full_name", "transform": "split_name", "transform_params": {"part": "family"}},
    {"resource_type": "patient", "direction": "inbound", "canonical_path": "birth_date", "external_path": "dob", "transform": "date_format", "transform_params": {"from": "%d/%m/%Y", "to": "iso"}},
    {"resource_type": "patient", "direction": "inbound", "canonical_path": "gender", "external_path": "sex", "transform": "code_map", "transform_params": {"map": {"M": "male", "F": "female"}, "default": "unknown"}},
    {"resource_type": "allergy", "direction": "inbound", "canonical_path": "external_id", "external_path": "id"},
    {"resource_type": "allergy", "direction": "inbound", "canonical_path": "substance", "external_path": "allergen", "required": True},
    {"resource_type": "allergy", "direction": "inbound", "canonical_path": "reaction", "external_path": "note"},
    {"resource_type": "allergy", "direction": "inbound", "canonical_path": "severity", "external_path": "severity_code", "transform": "code_map", "transform_params": {"map": {"MIL": "mild", "MOD": "moderate", "SEV": "severe"}, "default": "unknown"}},
    {"resource_type": "document", "direction": "outbound", "canonical_path": "patient_external_id", "external_path": "patient_no", "required": True},
    {"resource_type": "document", "direction": "outbound", "canonical_path": "title", "external_path": "title", "required": True},
    {"resource_type": "document", "direction": "outbound", "canonical_path": "doc_type", "external_path": "category", "transform": "code_map", "transform_params": {"map": {"clinical_note": "OPD_NOTE", "prescription": "RX", "discharge_summary": "DISCHARGE"}}},
    {"resource_type": "document", "direction": "outbound", "canonical_path": "approved_at", "external_path": "signed_on"},
    {"resource_type": "document", "direction": "outbound", "canonical_path": "author.name", "external_path": "doctor.name"},
    {"resource_type": "document", "direction": "outbound", "canonical_path": "author.registration_number", "external_path": "doctor.reg_no"},
    {"resource_type": "document", "direction": "outbound", "canonical_path": "sections", "external_path": "sections"},
    {"resource_type": "document", "direction": "outbound", "canonical_path": "idempotency_key", "external_path": "reference"},
]  # fmt: skip
