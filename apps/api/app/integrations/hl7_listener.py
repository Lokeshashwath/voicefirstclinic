"""HL7 v2 MLLP listener for one HL7 connection: ADT A01/A03/A04/A08 in, staged for review, always ACKed.

Runs as its own process (hospitals usually need a fixed IP and port):

    python -m app.integrations.hl7_listener --connection <id> --organization <id> --port 2575

- AA: staged (or already staged: the same message again is idempotent by content).
- AE: a malformed message (nothing staged). AR: an unsupported message type.
Nothing from a message is logged except its control id and outcome.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid

import structlog

from app.core.db import get_sessionmaker, set_tenant
from app.integrations.connectors import hl7v2
from app.integrations.models import EhrConnection
from app.integrations.staging import stage_record

log = structlog.get_logger(__name__)


async def handle_message(message: str, connection_id: uuid.UUID, organization_id: uuid.UUID) -> str:
    """Returns the ACK to send back."""
    try:
        event, cid, patient, encounter = hl7v2.parse_adt(message, str(connection_id))
    except ValueError as exc:
        code = "AR" if "Unsupported message type" in str(exc) else "AE"
        log.info("hl7_rejected", code=code)
        return hl7v2.ack(message, code, "Rejected: " + str(exc)[:60])
    async with get_sessionmaker()() as session:
        await set_tenant(session, organization_id)
        conn = await session.get(EhrConnection, connection_id)
        if conn is None or conn.connector_type != "hl7v2" or conn.status != "active":
            return hl7v2.ack(message, "AE", "Receiving is not enabled")
        ext = patient.external_id or ""
        await stage_record(session, conn, "patient", ext, patient.model_dump(mode="json"), ext)
        if encounter is not None:
            enc_id = encounter.external_id or f"{ext}:{cid}"
            await stage_record(session, conn, "encounter", enc_id, encounter.model_dump(mode="json"), ext)
        await session.commit()
    log.info("hl7_staged", control_id=cid, adt_event=event)
    return hl7v2.ack(message, "AA")


async def serve(
    connection_id: uuid.UUID,
    organization_id: uuid.UUID,
    host: str = "0.0.0.0",  # noqa: S104  (a listener container binds all interfaces)
    port: int = 2575,
) -> asyncio.Server:
    async def on_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                try:
                    message = await hl7v2.read_frame(reader, timeout_s=300)
                except (asyncio.IncompleteReadError, TimeoutError):
                    break
                writer.write(hl7v2.frame(await handle_message(message, connection_id, organization_id)))
                await writer.drain()
        except Exception:
            log.exception("hl7_connection_failed")
        finally:
            writer.close()

    return await asyncio.start_server(on_client, host, port, limit=hl7v2.MAX_MESSAGE)


def main() -> None:
    parser = argparse.ArgumentParser(description="HL7 v2 MLLP listener (ADT in, staged for review)")
    parser.add_argument("--connection", required=True, type=uuid.UUID)
    parser.add_argument("--organization", required=True, type=uuid.UUID)
    parser.add_argument("--host", default="0.0.0.0")  # noqa: S104  (a listener container binds all interfaces)
    parser.add_argument("--port", type=int, default=2575)
    args = parser.parse_args()

    async def run() -> None:
        server = await serve(args.connection, args.organization, args.host, args.port)
        log.info("hl7_listener_started", port=args.port, connection_id=str(args.connection))
        async with server:
            await server.serve_forever()

    asyncio.run(run())


if __name__ == "__main__":
    main()
