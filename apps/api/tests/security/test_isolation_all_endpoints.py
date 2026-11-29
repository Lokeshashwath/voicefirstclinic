"""Phase 6.6: extended tenant isolation. Every API operation with a resource id in its path is called by another
organization with organization A's real ids; none may succeed (2xx) or return A's data.

The operations come from the OpenAPI schema, so a new endpoint is covered automatically. A new kind of path
parameter without a fixture below fails the test until one is added.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from app.jobs.dispatch import drain
from tests.conftest import Account, unique_email
from tests.fakes.fhir_server import FhirState, build_fhir_app
from tests.integration.test_discharge import _admit
from tests.integration.test_ehr_integration import _connect, _test
from tests.integration.test_history import _signed_rx
from tests.integration.test_prescriptions import _ready_to_sign
from tests.integration.test_scribe import _ready, _say

API = "/api/v1"
ALLOWED = {400, 401, 403, 404, 405, 409, 415, 422, 428, 429}
# Shared reference data, readable by every organization by design (not tenant data).
NOT_TENANT_SCOPED = {"/api/v1/medicines/{medicine_id}"}


async def _org_a_resources(a: Account) -> dict[str, str]:
    await a.client.put(
        f"{API}/organizations/current", headers=a.headers, json={"operating_mode": "integrated"}
    )
    await _ready_to_sign(a)
    c = await _ready(a)
    turn = await _say(a, c, "patient", "I have had a fever for three days.")
    await _say(a, c, "doctor", "Take paracetamol 650 mg twice daily for three days.")
    stop = await a.client.post(f"{API}/consultations/{c['id']}/stop", headers=a.headers, json={})
    await drain()
    patient_id = c["patient_id"]
    allergy = (
        await a.client.post(
            f"{API}/patients/{patient_id}/allergies", headers=a.headers, json={"substance_text": "Penicillin"}
        )
    ).json()
    await _signed_rx(a, patient_id)
    rx = (
        await a.client.get(f"{API}/prescriptions", headers=a.headers, params={"patient_id": patient_id})
    ).json()[0]
    docs = (
        await a.client.get(f"{API}/documents", headers=a.headers, params={"patient_id": patient_id})
    ).json()
    enc = await _admit(a, patient_id)
    ds = (await a.client.post(f"{API}/discharge", headers=a.headers, json={"encounter_id": enc["id"]})).json()
    conn = await _connect(a, build_fhir_app(FhirState()))
    await _test(a, conn["id"])
    dept = (await a.client.post(f"{API}/departments", headers=a.headers, json={"name": "Cardiology"})).json()
    role = (
        await a.client.post(
            f"{API}/admin/roles", headers=a.headers, json={"name": "Clerk", "permissions": ["patient:read"]}
        )
    ).json()
    user = (
        await a.client.post(
            f"{API}/users",
            headers=a.headers,
            json={"email": unique_email(), "full_name": "Synthetic Nurse", "roles": ["nurse"]},
        )
    ).json()
    phrase = (
        await a.client.post(
            f"{API}/templates/phrases",
            headers=a.headers,
            json={"section": "treatment_plan", "title": "Fluids", "text": "Oral fluids."},
        )
    ).json()
    deletion = (
        await a.client.post(
            f"{API}/privacy/deletion-requests",
            headers=a.headers,
            json={"patient_id": patient_id, "scope": {"audio": True}, "reason": "Synthetic isolation test"},
        )
    ).json()
    correction = (
        await a.client.post(
            f"{API}/privacy/correction-requests",
            headers=a.headers,
            json={"patient_id": patient_id, "details": "Synthetic correction"},
        )
    ).json()
    template = (
        await a.client.post(
            f"{API}/prescriptions/templates",
            headers=a.headers,
            json={"name": "Fever", "prescription_id": rx["id"], "shared": True},
        )
    ).json()
    client = (
        await a.client.post(
            f"{API}/admin/api-clients",
            headers=a.headers,
            json={"name": "Partner", "scopes": ["patient:read"]},
        )
    ).json()
    glossary = (
        await a.client.post(
            f"{API}/translation/glossary",
            headers=a.headers,
            json={
                "term": "sore throat",
                "source_language": "en",
                "target_language": "kn",
                "preferred_translation": "ಗಂಟಲು ನೋವು",
            },
        )
    ).json()
    item = rx["content"]["items"][0]
    return {
        "patient_id": patient_id,
        "item_id": item["id"],
        "allergy_item_id": allergy["id"],
        "consultation_id": c["id"],
        "session_id": c["translation_session_id"],
        "transcript_id": turn["transcript"]["id"],
        "translation_id": turn["translation"]["id"] if turn.get("translation") else str(uuid.uuid4()),
        "note_id": stop.json().get("note_id") or str(uuid.uuid4()),
        "suggestion_id": str(uuid.uuid4()),
        "section": "assessment",
        "rx_id": rx["id"],
        "clarification_id": str(uuid.uuid4()),
        "warning_id": str(uuid.uuid4()),
        "template_id": template["id"],
        "document_id": docs[0]["id"],
        "encounter_id": enc["id"],
        "ds_id": ds["id"],
        "connection_id": conn["id"],
        "job_id": str(uuid.uuid4()),
        "record_id": str(uuid.uuid4()),
        "dept_id": dept["id"],
        "role_id": role["id"],
        "user_id": user["id"],
        "phrase_id": phrase["id"],
        "rid": deletion["id"],
        "cid": correction["id"],
        "api_client_id": client["id"],
        "org_id": a.org_id,
        "plan_id": str(uuid.uuid4()),
        "medicine_id": str(uuid.uuid4()),
        "entry_id": glossary["id"],
    }


def _fill(path: str, ids: dict[str, str]) -> str:
    def value(name: str) -> str:
        if name == "cid" and "/api-clients/" in path:
            return ids["api_client_id"]
        if name == "item_id" and path.startswith(f"{API}/patients/"):
            return ids["allergy_item_id"]
        assert name in ids, (
            f"No fixture for path parameter {{{name}}} in {path}: add one to the isolation suite"
        )
        return ids[name]

    return re.sub(r"\{([a-z_]+)\}", lambda m: value(m.group(1)), path)


async def test_no_endpoint_serves_another_organizations_resources(
    doctor: Account, other_org_doctor: Account, app: Any
) -> None:
    ids = await _org_a_resources(doctor)
    mrn = (await doctor.client.get(f"{API}/patients/{ids['patient_id']}", headers=doctor.headers)).json()[
        "mrn"
    ]
    spec = app.openapi()
    b = other_org_doctor
    checked, failures = 0, []
    for path, ops in spec["paths"].items():
        if "{" not in path or path in NOT_TENANT_SCOPED:
            continue
        url = _fill(path, ids)
        for method in ops:
            headers = {**b.headers, "If-Match": '"1"'}
            kwargs: dict[str, Any] = {"headers": headers}
            if method in ("post", "put", "patch"):
                kwargs["json"] = {}
            r = await b.client.request(method.upper(), url, **kwargs)
            checked += 1
            leaked = ids["patient_id"] in r.text and mrn in r.text
            if r.status_code not in ALLOWED or leaked:
                failures.append(
                    f"{method.upper()} {path} -> {r.status_code}{' (leaked data)' if leaked else ''}"
                )
    assert checked > 100
    # Positive control: the same URLs work for organization A, so the ids above are real.
    for path in (
        "/api/v1/patients/{patient_id}",
        "/api/v1/prescriptions/{rx_id}",
        "/api/v1/discharge/{ds_id}",
        "/api/v1/consultations/{consultation_id}",
        "/api/v1/integrations/connections/{connection_id}",
        "/api/v1/translation/sessions/{session_id}",
        "/api/v1/scribe/{note_id}",
        "/api/v1/documents/{document_id}/download",
    ):
        r = await doctor.client.get(_fill(path, ids), headers=doctor.headers)
        assert r.status_code == 200, (path, r.status_code)
    assert not failures, "Cross-tenant access:\n" + "\n".join(failures)
