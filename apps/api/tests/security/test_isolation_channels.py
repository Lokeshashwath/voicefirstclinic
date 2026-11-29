"""Phase 6.6 follow-up: tenant isolation outside HTTP request handlers.

The generated HTTP suite (test_isolation_all_endpoints.py) covers every REST operation. This covers the other
ways data moves: background jobs (a payload naming another organization), stored objects (keys and the data
keys that unlock them) and the WebSocket ticket flow (see test_translation_ws.py for the socket itself).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.core.errors import NotFound
from app.jobs.dispatch import drain, get_handler
from app.storage.objects import get_decrypted, put_encrypted
from tests.conftest import Account, synthetic_patient

API = "/api/v1"


async def _draft_note(acct: Account) -> tuple[str, str]:
    """A consultation with one turn, stopped: returns (note id, translation session id)."""
    p = await acct.client.post(f"{API}/patients", headers=acct.headers, json=synthetic_patient())
    c = (
        await acct.client.post(
            f"{API}/consultations",
            headers=acct.headers,
            json={"patient_id": p.json()["id"], "doctor_language": "en", "patient_language": "en"},
        )
    ).json()
    await acct.client.post(
        f"{API}/consultations/{c['id']}/consent",
        headers=acct.headers,
        json={"granted": True, "language_presented": "en"},
    )
    await acct.client.post(f"{API}/consultations/{c['id']}/start", headers=acct.headers)
    await acct.client.post(
        f"{API}/translation/sessions/{c['translation_session_id']}/text",
        headers=acct.headers,
        json={"speaker_role": "patient", "text": "Fever for 3 days"},
    )
    r = await acct.client.post(f"{API}/consultations/{c['id']}/stop", headers=acct.headers, json={})
    assert r.status_code == 200, r.text
    await drain()
    return str(r.json()["note_id"]), str(c["translation_session_id"])


async def test_a_job_naming_another_organization_finds_nothing(
    doctor: Account, other_org_doctor: Account, owner_conn: Any
) -> None:
    note_id, _ = await _draft_note(doctor)

    async def state() -> tuple[Any, ...]:
        row = (
            await owner_conn.execute(
                text("SELECT generation_status, updated_at FROM clinical_notes WHERE id = :i"), {"i": note_id}
            )
        ).one()
        return tuple(row)

    before = await state()
    handler = get_handler("scribe.generate")
    forged = {"org_id": other_org_doctor.org_id, "note_id": note_id, "user_id": other_org_doctor.user["id"]}
    with pytest.raises(NotFound):
        await handler(forged)  # bound to B's tenant, A's note does not exist
    assert await state() == before
    # positive control: the same note under its own organization is found (already drafted: a no-op)
    await handler({"org_id": doctor.org_id, "note_id": note_id, "user_id": doctor.user["id"]})
    assert await state() == before


async def test_object_keys_are_tenant_prefixed_and_data_keys_bound_to_their_object(owner_conn: Any) -> None:
    org_a, org_b = uuid.uuid4(), uuid.uuid4()
    a = await put_encrypted(org_a, "documents", b"%PDF synthetic A")
    b = await put_encrypted(org_b, "documents", b"%PDF synthetic B")
    assert a.key.startswith(f"org/{org_a}/") and b.key.startswith(f"org/{org_b}/")
    assert await get_decrypted(a.key, a.wrapped_key) == b"%PDF synthetic A"
    # A row pointing at another tenant's object with its own data key cannot read it (key wrap is bound to
    # the object key as associated data), and neither can the other object's data key.
    with pytest.raises(Exception):  # noqa: B017 (cryptography raises InvalidTag)
        await get_decrypted(b.key, a.wrapped_key)
    with pytest.raises(Exception):  # noqa: B017
        await get_decrypted(a.key, b.wrapped_key)

    misplaced = (
        await owner_conn.execute(
            text(
                "SELECT count(*) FROM medical_documents "
                "WHERE storage_key NOT LIKE 'org/' || organization_id::text || '/%'"
            )
        )
    ).scalar_one()
    assert misplaced == 0  # every stored document lives under its own organization's prefix


async def test_ws_ticket_for_another_organizations_session_is_refused(
    doctor: Account, other_org_doctor: Account
) -> None:
    _, ts_id = await _draft_note(doctor)
    r = await other_org_doctor.client.post(
        f"{API}/translation/sessions/{ts_id}/ws-ticket", headers=other_org_doctor.headers
    )
    assert r.status_code == 404
