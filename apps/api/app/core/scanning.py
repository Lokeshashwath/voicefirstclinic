"""Upload scanning. ``clamav`` streams the file to clamd (INSTREAM over TCP); ``none`` is for
development only and is refused in production (see ``Settings`` validation)."""

from __future__ import annotations

import asyncio
import struct

import structlog

from app.core.config import get_settings
from app.core.errors import AppError

log = structlog.get_logger(__name__)
CHUNK = 64 * 1024


class InfectedFile(AppError):
    status_code, code, title = 422, "file_rejected", "File rejected"


class ScannerUnavailable(AppError):
    status_code, code, title = 503, "scanner_unavailable", "Upload scanning unavailable"


async def _clamd_instream(host: str, port: int, data: bytes, timeout_s: float) -> str:
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout_s)
    try:
        writer.write(b"zINSTREAM\0")
        for i in range(0, len(data), CHUNK):
            chunk = data[i : i + CHUNK]
            writer.write(struct.pack(">I", len(chunk)) + chunk)
        writer.write(struct.pack(">I", 0))
        await writer.drain()
        reply = await asyncio.wait_for(reader.read(4096), timeout_s)
        return reply.rstrip(b"\0").decode(errors="replace")
    finally:
        writer.close()


async def scan_upload(data: bytes, *, purpose: str) -> None:
    """InfectedFile if the scanner finds something; ScannerUnavailable if unreachable (fail closed)."""
    settings = get_settings()
    if settings.upload_scanner == "none":
        return
    try:
        result = await _clamd_instream(
            settings.clamav_host, settings.clamav_port, data, settings.clamav_timeout_s
        )
    except (OSError, TimeoutError):
        log.error("upload_scanner_unreachable", purpose=purpose)
        raise ScannerUnavailable("Uploads cannot be checked right now. Try again shortly.") from None
    if result.endswith("OK"):
        return
    log.warning("upload_rejected", purpose=purpose, verdict="FOUND" if "FOUND" in result else "ERROR")
    raise InfectedFile("The file was rejected by the malware scanner.")
