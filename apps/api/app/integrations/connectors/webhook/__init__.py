"""Webhook connector (INTEGRATION_GUIDE.md section 4.4).

Outbound: ``document.approved`` / ``prescription.approved`` / ``discharge.approved`` events, delivered by the
outbox. Each request is signed: ``X-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>.<body>")>`` with
``X-Timestamp`` (unix seconds) and ``X-Event-Id`` (stable across retries, so the receiver can de-duplicate).
Inbound: :func:`verify` checks the same signature and a 5-minute replay window.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any, ClassVar

from app.integrations.auth import HmacCredentials, http_client, send
from app.integrations.canonical import (
    CanonicalClinicalDocument,
    CanonicalPatient,
    CanonicalPatientBundle,
    PatientQuery,
    ResourceKind,
)
from app.integrations.connectors.base import (
    Capabilities,
    ConnectionContext,
    ConnectionTestResult,
    ConnectorError,
    InboundUnsupported,
    PushResult,
    error_for_response,
    register_connector,
)

REPLAY_WINDOW_S = 300
EVENTS = {
    "clinical_note": "document.approved",
    "prescription": "prescription.approved",
    "discharge_summary": "discharge.approved",
}


def event_id(idempotency_key: str) -> str:
    return "evt_" + hashlib.sha256(idempotency_key.encode()).hexdigest()[:32]


def sign(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"sha256={mac}"


def verify(
    secret: str, timestamp: str | None, signature: str | None, body: bytes, *, now: float | None = None
) -> None:
    """Raises ConnectorError("auth") on a bad signature or a timestamp outside the replay window."""
    if not timestamp or not signature:
        raise ConnectorError("auth", "Missing X-Timestamp or X-Signature")
    try:
        ts = int(timestamp)
    except ValueError:
        raise ConnectorError("auth", "Invalid X-Timestamp") from None
    if abs((now or time.time()) - ts) > REPLAY_WINDOW_S:
        raise ConnectorError("auth", "The request is outside the 5-minute window")
    if not hmac.compare_digest(sign(secret, timestamp, body), signature):
        raise ConnectorError("auth", "Invalid signature")


class WebhookConnector:
    connector_type: ClassVar[str] = "webhook"

    def __init__(self, ctx: ConnectionContext) -> None:
        self.ctx = ctx

    def _secret(self) -> str:
        if self.ctx.auth_type != "hmac":
            raise ConnectorError("validation", "Webhook connections need HMAC authentication")
        return HmacCredentials.model_validate(self.ctx.credentials).secret

    async def _post(self, payload: dict[str, Any], evt: str) -> tuple[int, Any]:
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode()
        ts = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "X-Timestamp": ts,
            "X-Signature": sign(self._secret(), ts, body),
            "X-Event-Id": evt,
        }
        async with http_client(self.ctx) as client:
            r = await send(client, "POST", "", "Webhook delivery", content=body, headers=headers)
        if r.status_code >= 300:
            raise error_for_response(r, "Webhook delivery")
        try:
            data = r.json() if r.content else None
        except ValueError:
            data = None
        return r.status_code, data

    async def test_connection(self) -> ConnectionTestResult:
        started = time.monotonic()
        try:
            await self._post({"event": "ping", "id": "evt_ping", "occurred_at": int(time.time())}, "evt_ping")
        except ConnectorError as exc:
            return ConnectionTestResult(
                ok=False,
                reachable=exc.kind != "transient",
                authenticated=exc.kind not in ("auth", "transient"),
                message=exc.message,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        return ConnectionTestResult(
            ok=True,
            reachable=True,
            authenticated=True,
            message="Delivered a signed ping event.",
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    async def discover_capabilities(self) -> Capabilities:
        return Capabilities(resources={"event": ["create"]}, outbound_documents=True)

    async def search_patients(self, query: PatientQuery) -> list[CanonicalPatient]:
        raise InboundUnsupported("patient search (webhooks only receive pushed events)")

    async def fetch_patient_bundle(
        self, external_patient_id: str, include: set[ResourceKind]
    ) -> CanonicalPatientBundle:
        raise InboundUnsupported("reading patients (webhooks only receive pushed events)")

    async def push_document(
        self, doc: CanonicalClinicalDocument, idempotency_key: str, patient_external_id: str | None
    ) -> PushResult:
        evt = event_id(idempotency_key)
        payload = {
            "event": EVENTS[doc.doc_type],
            "id": evt,
            "idempotency_key": idempotency_key,
            "occurred_at": doc.approved_at.isoformat(),
            "patient_external_id": patient_external_id,
            "data": doc.model_dump(mode="json"),  # the PDF is excluded from serialization by the model
        }
        status, _ = await self._post(payload, evt)
        return PushResult(
            status="created" if status in (200, 201, 202, 204) else "already_exists",
            external_id=evt,
            external_resource_type="event",
            raw_status_code=status,
        )


@register_connector("webhook")
def _factory(ctx: ConnectionContext) -> WebhookConnector:
    return WebhookConnector(ctx)
