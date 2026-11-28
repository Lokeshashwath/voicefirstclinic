"""Phase 5: webhooks (signed outbound events, verified inbound staging) and HL7 v2 over MLLP."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.integrations import worker
from app.integrations.connectors import hl7v2
from app.integrations.connectors.base import ConnectorError
from app.integrations.connectors.webhook import sign, verify
from tests.conftest import Account
from tests.integration.test_ehr_integration import INT, _connect, _jobs, _link_directly, _mode, owner_exec
from tests.integration.test_history import _signed_rx
from tests.integration.test_prescriptions import _patient, _ready_to_sign

SECRET = "whsec_" + "a1b2c3d4" * 6


def _receiver(events: list[dict[str, Any]]) -> FastAPI:
    app = FastAPI()
    seen: set[str] = set()

    @app.post("/")
    async def receive(request: Request) -> Any:
        body = await request.body()
        try:
            verify(SECRET, request.headers.get("x-timestamp"), request.headers.get("x-signature"), body)
        except ConnectorError:
            return JSONResponse({"error": "bad signature"}, status_code=401)
        evt = request.headers["x-event-id"]
        if evt in seen:
            return JSONResponse({"status": "duplicate"}, status_code=200)
        seen.add(evt)
        events.append(json.loads(body))
        return JSONResponse({"status": "ok"}, status_code=202)

    return app


async def test_outbound_webhook_is_signed_and_deduplicated(doctor: Account) -> None:
    events: list[dict[str, Any]] = []
    await _mode(doctor, "integrated")
    conn = await _connect(
        doctor,
        _receiver(events),
        name="Hospital events",
        connector_type="webhook",
        base_url="http://hooks.test",
        auth_type="hmac",
        credentials={"secret": SECRET},
    )
    tested = (await doctor.client.post(f"{INT}/connections/{conn['id']}/test", headers=doctor.headers)).json()
    assert tested["result"]["ok"] and events[0]["event"] == "ping"
    await _ready_to_sign(doctor)
    await _signed_rx(doctor, (await _patient(doctor))["id"])
    assert (await worker.run_once()) == {"succeeded": 1}
    evt = events[-1]
    assert evt["event"] == "prescription.approved" and evt["data"]["status"] == "approved"
    assert "pdf" not in evt["data"]  # never serialized into events
    job = (await _jobs(doctor))[0]
    assert job["external_id"] == evt["id"]
    await owner_exec("UPDATE synchronization_jobs SET status='pending' WHERE id=:i", i=uuid.UUID(job["id"]))
    await worker.run_once()
    assert (
        len([e for e in events if e["event"] != "ping"]) == 1
    )  # same X-Event-Id: the receiver de-duplicates


def _signed(
    body: dict[str, Any], *, ts: int | None = None, secret: str = SECRET
) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(body).encode()
    stamp = str(ts if ts is not None else int(time.time()))
    return raw, {
        "Content-Type": "application/json",
        "X-Timestamp": stamp,
        "X-Signature": sign(secret, stamp, raw),
    }


async def test_inbound_webhook_verifies_signature_and_window(
    doctor: Account, client: httpx.AsyncClient
) -> None:
    await _mode(doctor, "integrated")
    conn = await _connect(
        doctor,
        FastAPI(),
        name="Inbound",
        connector_type="webhook",
        base_url="http://hooks.test",
        auth_type="hmac",
        credentials={"secret": SECRET},
    )
    # inbound-only receiver: activate without testing an outbound endpoint
    await owner_exec("UPDATE ehr_connections SET status='active' WHERE id=:i", i=uuid.UUID(conn["id"]))
    url = f"/api/v1/webhooks/inbound/{conn['id']}"
    event = {
        "event": "patient.updated",
        "data": {
            "resource_type": "patient",
            "external_id": "HIS-501",
            "resource": {
                "given_name": "Kavya",
                "family_name": "Synthetic",
                "gender": "female",
                "birth_date": "1990-01-02",
            },
        },
    }
    raw, headers = _signed(event)
    r = await client.post(url, content=raw, headers=headers)
    assert r.status_code == 202, r.text
    record_id = r.json()["record_id"]
    r2 = await client.post(url, content=raw, headers=headers)  # replay inside the window: same staged record
    assert r2.status_code == 202 and r2.json()["record_id"] == record_id
    staged = (await doctor.client.get(f"{INT}/staged", headers=doctor.headers)).json()
    assert [s["id"] for s in staged] == [record_id] and staged[0]["payload"]["given_name"] == "Kavya"
    patients = (await doctor.client.get("/api/v1/patients", headers=doctor.headers)).json()
    assert patients["items"] == []  # staged only: nothing merged automatically

    raw, headers = _signed(event, secret="whsec_wrong_" + "0" * 40)
    assert (await client.post(url, content=raw, headers=headers)).status_code == 401
    raw, headers = _signed(event, ts=int(time.time()) - 600)
    assert (await client.post(url, content=raw, headers=headers)).status_code == 401  # outside 5 minutes
    raw, headers = _signed(event)
    tampered = raw.replace(b"Kavya", b"Mallory")
    assert (await client.post(url, content=tampered, headers=headers)).status_code == 401
    bad, headers = _signed(
        {
            "event": "x",
            "data": {"resource_type": "patient", "external_id": "HIS-9", "resource": {"gender": "female"}},
        }
    )
    r = await client.post(url, content=bad, headers=headers)
    assert r.status_code == 400 and "given_name" in r.json()["detail"]  # malformed inbound data rejected
    unknown = f"/api/v1/webhooks/inbound/{uuid.uuid4()}"
    raw, headers = _signed(event)
    assert (await client.post(unknown, content=raw, headers=headers)).status_code == 404


# --- HL7 v2 ----------------------------------------------------------------------------------------


class MllpPeer:
    """A synthetic HIS: ACKs MDM messages and de-duplicates by MSH-10."""

    def __init__(self, code: str = "AA") -> None:
        self.code = code
        self.messages: list[str] = []
        self.control_ids: set[str] = set()
        self.server: asyncio.Server | None = None

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            msg = await hl7v2.read_frame(reader)
        except asyncio.IncompleteReadError:  # a connection test: connect and close
            writer.close()
            return
        cid = hl7v2.field(hl7v2.find(hl7v2.segments(msg), "MSH") or [], 10)
        if cid not in self.control_ids:
            self.control_ids.add(cid)
            self.messages.append(msg)
        writer.write(hl7v2.frame(hl7v2.ack(msg, self.code)))
        await writer.drain()
        writer.close()

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0, limit=hl7v2.MAX_MESSAGE)
        return int(self.server.sockets[0].getsockname()[1])


async def test_hl7_mdm_t02_with_ack_and_control_id_idempotency(doctor: Account) -> None:
    peer = MllpPeer()
    port = await peer.start()
    await _mode(doctor, "integrated")
    conn = await _connect(
        doctor, FastAPI(), name="HIS HL7", connector_type="hl7v2", base_url=f"mllp://127.0.0.1:{port}"
    )
    tested = (await doctor.client.post(f"{INT}/connections/{conn['id']}/test", headers=doctor.headers)).json()
    assert tested["result"]["ok"] and tested["capabilities"]["outbound_documents"]
    patient = await _patient(doctor)
    await _link_directly(conn["id"], patient["id"], "HIS-PID-88")
    await _ready_to_sign(doctor)
    await _signed_rx(doctor, patient["id"])
    assert (await worker.run_once()) == {"succeeded": 1}
    msg = peer.messages[0]
    segs = hl7v2.segments(msg)
    assert hl7v2.field(hl7v2.find(segs, "MSH") or [], 9) == "MDM^T02^MDM_T02"
    assert hl7v2.field(hl7v2.find(segs, "PID") or [], 3).startswith("HIS-PID-88")
    assert any(s[0] == "OBX" and hl7v2.field(s, 2) == "ED" for s in segs)  # the PDF
    job = (await _jobs(doctor))[0]
    assert job["external_id"] == hl7v2.field(hl7v2.find(segs, "MSH") or [], 10)
    assert peer.server is not None
    peer.server.close()


async def test_hl7_application_error_is_retried(doctor: Account) -> None:
    peer = MllpPeer(code="AE")
    port = await peer.start()
    await _mode(doctor, "integrated")
    conn = await _connect(
        doctor, FastAPI(), name="HIS HL7", connector_type="hl7v2", base_url=f"mllp://127.0.0.1:{port}"
    )
    await doctor.client.post(f"{INT}/connections/{conn['id']}/test", headers=doctor.headers)
    patient = await _patient(doctor)
    await _link_directly(conn["id"], patient["id"], "HIS-PID-89")
    await _ready_to_sign(doctor)
    await _signed_rx(doctor, patient["id"])
    assert (await worker.run_once()) == {"failed_retryable": 1}
    assert peer.server is not None
    peer.server.close()


def test_adt_parsing_and_malformed_messages() -> None:
    adt = "\r".join(
        [
            "MSH|^~\\&|HIS|CITY|CC|CC|20261128093000||ADT^A01^ADT_A01|MSG0001|P|2.5",
            "EVN|A01|20261128093000",
            "PID|1||H-2001^^^CITY^MR~ABHA-12-3456^^^ABHA^NH||Synthetic^Ravi||19750301|M",
            "|".join(["PV1", "1", "I", "W2^B5"] + [""] * 15 + ["V-9001"] + [""] * 24 + ["20261128090000"]),
        ]
    )
    event, cid, patient, enc = hl7v2.parse_adt(adt, "conn-1")
    assert (event, cid) == ("admit", "MSG0001")
    assert (
        patient.external_id == "H-2001"
        and patient.given_name == "Ravi"
        and patient.family_name == "Synthetic"
    )
    assert patient.gender == "male" and str(patient.birth_date) == "1975-03-01"
    assert enc is not None and enc.encounter_type == "inpatient" and enc.external_id == "V-9001"
    for bad in (
        "MSH|^~\\&|HIS|CITY|CC|CC|2026||ORU^R01|M2|P|2.5\rPID|1||X||A^B",  # wrong type
        "MSH|^~\\&|HIS|CITY|CC|CC|2026||ADT^A01|M3|P|2.5",  # no PID
        "MSH|^~\\&|HIS|CITY|CC|CC|2026||ADT^A01||P|2.5\rPID|1||X||A^B",  # no control id
        "MSH|^~\\&|HIS|CITY|CC|CC|2026||ADT^A01|M4|P|2.5\rPID|1||||A^B",  # no identifier
    ):
        with pytest.raises(ValueError):
            hl7v2.parse_adt(bad, "conn-1")
    assert hl7v2.escape("a|b^c") == "a\\F\\b\\S\\c" and hl7v2.unescape("a\\F\\b") == "a|b"


async def test_hl7_listener_stages_adt_and_acks(doctor: Account) -> None:
    from app.integrations.hl7_listener import serve

    await _mode(doctor, "integrated")
    conn = await _connect(
        doctor, FastAPI(), name="HIS ADT in", connector_type="hl7v2", base_url="mllp://127.0.0.1:2575"
    )
    await owner_exec("UPDATE ehr_connections SET status='active' WHERE id=:i", i=uuid.UUID(conn["id"]))
    server = await serve(uuid.UUID(conn["id"]), uuid.UUID(doctor.org_id), "127.0.0.1", 0)
    port = int(server.sockets[0].getsockname()[1])

    async def send(message: str) -> str:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(hl7v2.frame(message))
        await writer.drain()
        reply = await hl7v2.read_frame(reader)
        writer.close()
        return hl7v2.field(hl7v2.find(hl7v2.segments(reply), "MSA") or [], 1)

    adt = "\r".join(
        [
            r"MSH|^~\&|HIS|CITY|CC|CC|20261128093000||ADT^A04^ADT_A01|MSG-7001|P|2.5",
            "PID|1||H-3001^^^CITY^MR||Synthetic^Lakshmi||19680210|F",
            "PV1|1|O",
        ]
    )
    assert await send(adt) == "AA"
    assert await send(adt) == "AA"  # a resend is idempotent
    staged = (await doctor.client.get(f"{INT}/staged", headers=doctor.headers)).json()
    assert (
        len(staged) == 1
        and staged[0]["payload"]["given_name"] == "Lakshmi"
        and staged[0]["external_id"] == "H-3001"
    )
    assert await send("MSH|^~\\&|HIS|CITY|CC|CC|2026||ADT^A01|MSG-7002|P|2.5\rPID|1||||Synthetic^X") == "AE"
    assert await send("MSH|^~\\&|HIS|CITY|CC|CC|2026||ORU^R01|MSG-7003|P|2.5\rPID|1||H-1||A^B") == "AR"
    assert len((await doctor.client.get(f"{INT}/staged", headers=doctor.headers)).json()) == 1
    server.close()
