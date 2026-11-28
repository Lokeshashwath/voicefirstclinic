"""Build the runtime context a connector works with."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_json
from app.integrations.connectors.base import Capabilities, ConnectionContext
from app.integrations.mapping import Rule
from app.integrations.models import EhrConnection, EhrFieldMapping

# Tests and the outage drill swap in an in-process transport per connection. Never set by request handlers.
TRANSPORT_OVERRIDE: dict[uuid.UUID, Any] = {}


def context_for(conn: EhrConnection) -> ConnectionContext:
    creds = decrypt_json(conn.credentials_enc) if conn.credentials_enc else {}
    return ConnectionContext(
        connection_id=conn.id,
        organization_id=conn.organization_id,
        base_url=conn.base_url,
        auth_type=conn.auth_type,
        credentials=creds if isinstance(creds, dict) else {},
        settings=dict(conn.settings or {}),
        capabilities=Capabilities.model_validate(conn.capabilities or {}),
        transport=TRANSPORT_OVERRIDE.get(conn.id),
    )


async def load_mappings(
    session: AsyncSession, conn: EhrConnection
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    rows = (
        await session.execute(
            select(EhrFieldMapping).where(
                EhrFieldMapping.organization_id == conn.organization_id,
                EhrFieldMapping.connection_id == conn.id,
                EhrFieldMapping.is_active.is_(True),
            )
        )
    ).scalars()
    out: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for m in rows:
        out.setdefault(m.resource_type, {}).setdefault(m.direction, []).append(
            Rule(
                canonical_path=m.canonical_path,
                external_path=m.external_path,
                transform=m.transform,
                transform_params=m.transform_params,
                required=m.required,
            ).model_dump()
        )
    return out


async def context(session: AsyncSession, conn: EhrConnection) -> ConnectionContext:
    """Connector context with decrypted credentials (in memory only) and the active field mappings."""
    ctx = context_for(conn)
    ctx.settings["_mappings"] = await load_mappings(session, conn)
    return ctx
