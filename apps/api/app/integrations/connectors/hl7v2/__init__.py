"""HL7 v2 connector over MLLP (INTEGRATION_GUIDE.md section 4.5).

Outbound: MDM^T02 (document notification with content): the document text in OBX TX segments and the PDF as
a base64 ED segment. MSH-10 (message control id) is derived from the idempotency key, so a retry carries the
same control id and the receiver can de-duplicate. Every message must be ACKed: AA = delivered, AE/AR = error.
Inbound: ADT^A01/A03/A04/A08 are parsed into canonical patient and encounter records for staging.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import time
from datetime import date, datetime
from typing import Any, ClassVar
from urllib.parse import urlparse

from app.integrations.canonical import (
    CanonicalClinicalDocument,
    CanonicalEncounter,
    CanonicalPatient,
    CanonicalPatientBundle,
    Identifier,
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
    register_connector,
)

SB, EB, CR = b"\x0b", b"\x1c", b"\r"
MAX_MESSAGE = 8 * 1024 * 1024
ADT_EVENTS = {"A01": "admit", "A03": "discharge", "A04": "register", "A08": "update"}
DOC_TYPES = {"clinical_note": "CN", "prescription": "PN", "discharge_summary": "DS"}


def escape(value: str) -> str:
    """HL7 escape sequences for the default delimiters |^~\\&, and no segment breaks inside a field."""
    out = (
        value.replace("\\", "\\E\\")
        .replace("|", "\\F\\")
        .replace("^", "\\S\\")
        .replace("~", "\\R\\")
        .replace("&", "\\T\\")
    )
    return out.replace("\r", " ").replace("\n", " ")


def unescape(value: str) -> str:
    return (
        value.replace("\\F\\", "|")
        .replace("\\S\\", "^")
        .replace("\\R\\", "~")
        .replace("\\T\\", "&")
        .replace("\\E\\", "\\")
    )


def frame(message: str) -> bytes:
    return SB + message.encode("utf-8") + EB + CR


async def read_frame(reader: asyncio.StreamReader, timeout_s: float = 30.0) -> str:
    start = await asyncio.wait_for(reader.readuntil(SB), timeout_s)
    del start
    data = await asyncio.wait_for(reader.readuntil(EB + CR), timeout_s)
    if len(data) > MAX_MESSAGE:
        raise ConnectorError("validation", "The HL7 message is too large")
    return data[: -len(EB + CR)].decode("utf-8", errors="replace")


def control_id(idempotency_key: str) -> str:
    return hashlib.sha256(idempotency_key.encode()).hexdigest()[:20].upper()


def _ts(dt: datetime | None = None) -> str:
    return (dt or datetime.now()).strftime("%Y%m%d%H%M%S")


def segments(message: str) -> list[list[str]]:
    return [seg.split("|") for seg in message.replace("\n", "\r").split("\r") if seg.strip()]


def field(seg: list[str], n: int) -> str:
    """HL7 field n (1-based; MSH is offset because MSH-1 is the field separator itself)."""
    i = n - 1 if seg and seg[0] == "MSH" else n
    return seg[i] if i < len(seg) else ""


def find(segs: list[list[str]], name: str) -> list[str] | None:
    return next((s for s in segs if s and s[0] == name), None)


def mdm_t02(
    doc: CanonicalClinicalDocument, idempotency_key: str, patient_external_id: str, settings: dict[str, Any]
) -> str:
    sending = escape(str(settings.get("sending_facility", "CLINICALCOPILOT")))
    receiving = escape(str(settings.get("receiving_application", "HIS")))
    cid = control_id(idempotency_key)
    p = doc.patient
    name = f"{escape(p.family_name or '')}^{escape(p.given_name)}"
    sex = {"male": "M", "female": "F", "other": "O"}.get(p.gender, "U")
    dob = p.birth_date.strftime("%Y%m%d") if p.birth_date else ""
    lines = [
        f"MSH|^~\\&|CLINICALCOPILOT|{sending}|{receiving}|{receiving}|{_ts()}||MDM^T02^MDM_T02|{cid}|P|2.5",
        f"EVN|T02|{_ts()}",
        f"PID|1||{escape(patient_external_id)}^^^{receiving}^PI||{name}||{dob}|{sex}",
        "PV1|1|O",
        f"TXA|1|{DOC_TYPES[doc.doc_type]}|TX|{_ts(doc.approved_at)}|{escape(doc.author.name)}|||||||"
        f"{escape(doc.local_id)}:v{doc.version}|||||AU",  # TXA-12 unique document number, TXA-17 status
    ]
    n = 0
    for s in doc.sections:
        for line in s.lines:
            n += 1
            lines.append(f"OBX|{n}|TX|{escape(s.key)}^{escape(s.title)}||{escape(line)}||||||F")
    if doc.pdf:
        n += 1
        data = base64.b64encode(doc.pdf).decode()
        lines.append(f"OBX|{n}|ED|PDF^Document PDF||^application^pdf^Base64^{data}||||||F")
    return "\r".join(lines)


def ack(message: str, code: str = "AA", text: str = "") -> str:
    segs = segments(message)
    msh = find(segs, "MSH") or ["MSH"]
    cid = field(msh, 10) or "UNKNOWN"
    return "\r".join(
        [
            f"MSH|^~\\&|CLINICALCOPILOT|CLINICALCOPILOT|{field(msh, 3)}|{field(msh, 4)}|{_ts()}"
            f"||ACK|ACK{cid[:16]}|P|2.5",
            f"MSA|{code}|{cid}|{escape(text)[:80]}",
        ]
    )


def parse_ack(message: str, expected_control_id: str) -> None:
    msa = find(segments(message), "MSA")
    if msa is None:
        raise ConnectorError("validation", "The receiver answered without an MSA segment")
    code, cid = field(msa, 1), field(msa, 2)
    if cid != expected_control_id:
        raise ConnectorError("transient", "The ACK refers to another message")
    if code in ("AA", "CA"):
        return
    if code in ("AR", "CR"):
        raise ConnectorError("validation", "The receiver rejected the message (AR)")
    raise ConnectorError("transient", f"The receiver reported an application error ({code or 'no code'})")


def _hl7_date(value: str) -> date | None:
    try:
        return datetime.strptime(value[:8], "%Y%m%d").date() if len(value) >= 8 else None
    except ValueError:
        return None


def _hl7_datetime(value: str) -> datetime | None:
    try:
        return datetime.strptime(value[:12], "%Y%m%d%H%M") if len(value) >= 12 else None
    except ValueError:
        return None


def parse_adt(
    message: str, connection_id: str
) -> tuple[str, str, CanonicalPatient, CanonicalEncounter | None]:
    """Returns (event, control id, patient, encounter). Raises ValueError for anything malformed."""
    segs = segments(message)
    msh, pid = find(segs, "MSH"), find(segs, "PID")
    if msh is None or pid is None:
        raise ValueError("ADT messages need MSH and PID segments")
    mtype = field(msh, 9).split("^")
    if len(mtype) < 2 or mtype[0] != "ADT" or mtype[1] not in ADT_EVENTS:
        raise ValueError("Unsupported message type (expected ADT^A01/A03/A04/A08)")
    cid = field(msh, 10)
    if not cid:
        raise ValueError("MSH-10 (message control id) is missing")
    ids = [r.split("^") for r in field(pid, 3).split("~") if r]
    if not ids or not ids[0][0]:
        raise ValueError("PID-3 (patient identifier) is missing")
    names = field(pid, 5).split("~")[0].split("^")
    family, given = unescape(names[0]) if names else "", unescape(names[1]) if len(names) > 1 else ""
    if not given and not family:
        raise ValueError("PID-5 (patient name) is missing")
    sex = {"M": "male", "F": "female", "O": "other"}.get(field(pid, 8)[:1].upper(), "unknown")
    source = f"ehr:{connection_id}"
    patient = CanonicalPatient(
        identifiers=[
            Identifier(system=(r[3] if len(r) > 3 and r[3] else "urn:hl7:pid"), value=unescape(r[0]))
            for r in ids
            if r[0]
        ][:10],
        external_id=unescape(ids[0][0])[:64],
        given_name=(given or family)[:100],
        family_name=(family if given else None),
        birth_date=_hl7_date(field(pid, 7)),
        gender=sex,
        source=source,
    )
    pv1 = find(segs, "PV1")
    encounter = None
    if pv1 is not None:
        cls = field(pv1, 2)[:1].upper()
        visit = field(pv1, 19).split("^")[0]
        encounter = CanonicalEncounter(
            external_id=unescape(visit)[:64] or None,
            encounter_type={"I": "inpatient", "O": "outpatient", "E": "emergency"}.get(cls, "other"),
            status={"A01": "in-progress", "A03": "finished"}.get(mtype[1], "unknown"),
            start=_hl7_datetime(field(pv1, 44)),
            end=_hl7_datetime(field(pv1, 45)),
            source=source,
        )
    return ADT_EVENTS[mtype[1]], cid, patient, encounter


class Hl7v2Connector:
    connector_type: ClassVar[str] = "hl7v2"

    def __init__(self, ctx: ConnectionContext) -> None:
        self.ctx = ctx
        u = urlparse(ctx.base_url)
        if u.scheme != "mllp" or not u.hostname or not u.port:
            raise ConnectorError("validation", "HL7 v2 connections need an address like mllp://host:port")
        self.host, self.port = u.hostname, u.port

    async def _exchange(self, message: str) -> str:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port, limit=MAX_MESSAGE), self.ctx.timeout_s
            )
        except (OSError, TimeoutError):
            raise ConnectorError("transient", "The HL7 receiver could not be reached") from None
        try:
            writer.write(frame(message))
            await writer.drain()
            return await read_frame(reader, self.ctx.timeout_s)
        except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            raise ConnectorError("transient", "No ACK from the HL7 receiver") from None
        finally:
            writer.close()

    async def test_connection(self) -> ConnectionTestResult:
        started = time.monotonic()
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), self.ctx.timeout_s
            )
            writer.close()
            del reader
        except (OSError, TimeoutError):
            return ConnectionTestResult(
                ok=False,
                reachable=False,
                authenticated=False,
                message="The HL7 receiver could not be reached",
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        return ConnectionTestResult(
            ok=True,
            reachable=True,
            authenticated=True,
            version="2.5",
            message="MLLP port reachable.",
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    async def discover_capabilities(self) -> Capabilities:
        return Capabilities(resources={"MDM_T02": ["create"], "ADT": ["receive"]}, outbound_documents=True)

    async def search_patients(self, query: PatientQuery) -> list[CanonicalPatient]:
        raise InboundUnsupported("patient search (HL7 v2 patients arrive as ADT messages)")

    async def fetch_patient_bundle(
        self, external_patient_id: str, include: set[ResourceKind]
    ) -> CanonicalPatientBundle:
        raise InboundUnsupported("reading patients (HL7 v2 patients arrive as ADT messages)")

    async def push_document(
        self, doc: CanonicalClinicalDocument, idempotency_key: str, patient_external_id: str | None
    ) -> PushResult:
        if not patient_external_id:
            raise ConnectorError(
                "validation", "The patient is not linked to this HIS. Link the patient first, then retry."
            )
        msg = mdm_t02(doc, idempotency_key, patient_external_id, self.ctx.settings)
        cid = control_id(idempotency_key)
        parse_ack(await self._exchange(msg), cid)
        return PushResult(
            status="created", external_id=cid, external_resource_type="MDM^T02", raw_status_code=None
        )


@register_connector("hl7v2")
def _factory(ctx: ConnectionContext) -> Hl7v2Connector:
    return Hl7v2Connector(ctx)
