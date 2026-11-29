"""Re-encrypt everything under the current master key after a key rotation (docs/runbooks/key-rotation.md).

    ENCRYPTION_MASTER_KEY=<new> ENCRYPTION_KEY_ID=2 ENCRYPTION_PREVIOUS_KEYS=1:<old> \
        uv run python -m app.cli.rotate_encryption_key [--dry-run]

Runs as the database owner (row-level security does not hide rows from it), in batches, resumable: rows
already under the current key id are skipped, so it can be stopped and rerun. Prints counts, never values.
When it reports zero remaining, remove the old key from ENCRYPTION_PREVIOUS_KEYS and restart the services.
Stored objects keep their data; only their wrapped data keys are re-wrapped (no object is rewritten).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from app.core.config import get_settings
from app.core.crypto import current_key_id, decrypt_bytes, encrypt_bytes, key_id_of

# (table, primary key, encrypted column, column holding the associated data or None)
COLUMNS: tuple[tuple[str, str, str, str | None], ...] = (
    ("patients", "id", "phone_enc", None),
    ("patients", "id", "email_enc", None),
    ("patients", "id", "address_enc", None),
    ("patients", "id", "emergency_contact_enc", None),
    ("patient_identifiers", "id", "value_enc", None),
    ("users", "id", "phone_enc", None),
    ("users", "id", "mfa_secret_enc", None),
    ("ehr_connections", "id", "credentials_enc", None),
    ("external_records", "id", "payload_enc", None),
    ("medical_documents", "id", "wrapped_key", "storage_key"),
    ("doctors", "id", "signature_wrapped_key", "signature_storage_key"),
)
BATCH = 500


async def _column(
    conn: AsyncConnection, table: str, pk: str, col: str, aad_col: str | None, dry_run: bool
) -> tuple[int, int]:
    kid = current_key_id()
    done = remaining = 0
    aad_sel = f", {aad_col}" if aad_col else ""
    last = None
    while True:
        where = f"{col} IS NOT NULL AND length({col}) > 2 AND get_byte({col}, 2) <> :kid"
        if last is not None:
            where += f" AND {pk} > :last"
        rows = (
            await conn.execute(
                text(f"SELECT {pk}, {col}{aad_sel} FROM {table} WHERE {where} ORDER BY {pk} LIMIT :n"),  # noqa: S608
                {"kid": kid, "last": last, "n": BATCH},
            )
        ).all()
        if not rows:
            return done, remaining
        for row in rows:
            blob = bytes(row[1])
            aad = str(row[2]).encode() if aad_col and row[2] is not None else None
            if dry_run:
                remaining += 1
                continue
            fresh = encrypt_bytes(decrypt_bytes(blob, aad), aad)
            await conn.execute(
                text(f"UPDATE {table} SET {col} = :v WHERE {pk} = :id"),  # noqa: S608  (names from COLUMNS)
                {"v": fresh, "id": row[0]},
            )
            done += 1
        last = rows[-1][0]
        if not dry_run:
            await conn.commit()


async def _logos(conn: AsyncConnection, dry_run: bool) -> tuple[int, int]:
    """Organization logos: the wrapped key lives in organizations.settings.branding (base64)."""
    done = remaining = 0
    rows = (
        await conn.execute(text("SELECT id, settings FROM organizations WHERE settings ? 'branding'"))
    ).all()
    for org_id, settings in rows:
        b = (settings or {}).get("branding") or {}
        if not b.get("logo_wrapped_key"):
            continue
        blob = base64.b64decode(b["logo_wrapped_key"])
        if key_id_of(blob) == current_key_id():
            continue
        if dry_run:
            remaining += 1
            continue
        aad = str(b["logo_key"]).encode()
        b["logo_wrapped_key"] = base64.b64encode(encrypt_bytes(decrypt_bytes(blob, aad), aad)).decode()
        settings["branding"] = b
        await conn.execute(
            text("UPDATE organizations SET settings = CAST(:s AS jsonb) WHERE id = :i"),
            {"s": json.dumps(settings), "i": org_id},
        )
        done += 1
    if not dry_run:
        await conn.commit()
    return done, remaining


async def main(dry_run: bool) -> int:
    engine = create_async_engine(get_settings().database_owner_url)
    total_left = 0
    async with engine.connect() as conn:
        for table, pk, col, aad in COLUMNS:
            done, left = await _column(conn, table, pk, col, aad, dry_run)
            total_left += left
            print(f"{table}.{col}: re-encrypted {done}, still under an old key {left}")
        done, left = await _logos(conn, dry_run)
        total_left += left
        print(f"organizations.settings.branding.logo: re-encrypted {done}, still under an old key {left}")
    await engine.dispose()
    label = "would re-encrypt" if dry_run else "remaining under old keys"
    print(f"current key id {current_key_id()}; {label}: {total_left}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Re-encrypt data under the current master key")
    ap.add_argument("--dry-run", action="store_true", help="count what would be re-encrypted, change nothing")
    raise SystemExit(asyncio.run(main(ap.parse_args().dry_run)))
