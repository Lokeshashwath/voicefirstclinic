"""SMART App Launch (EHR launch and standalone launch) with PKCE.

1. The EHR opens ``/smart/launch?iss=<fhir base>&launch=<opaque>`` in our web app (standalone: no ``launch``).
2. :func:`authorize` accepts ``iss`` only if it is the address of one of the organization's SMART App Launch
   connections (never an arbitrary server), discovers its endpoints, and returns the authorization URL with a
   PKCE S256 challenge. The state, verifier and user are kept in Redis for 10 minutes, single use.
3. The EHR redirects to ``/smart/callback?code&state``; :func:`callback` exchanges the code. The token is
   used for nothing else and never stored; only the launch context (patient, encounter) is kept.
4. A linked patient opens a new consultation. An unlinked one is staged for review first (never auto-linked).
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import uuid
from dataclasses import replace
from typing import Any
from urllib.parse import urlencode

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, NotFound
from app.core.redis import get_redis
from app.integrations.auth import SmartAppLaunchCredentials, http_client, send, smart_configuration
from app.integrations.connectors.base import ConnectorError, connector_for
from app.integrations.contexts import context
from app.integrations.models import EhrConnection
from app.integrations.staging import linked_patient_id, stage_bundle

STATE_TTL_S = 600
_PREFIX = "smart:state:"


class AuthorizeOut(BaseModel):
    authorize_url: str
    connection_id: uuid.UUID


class LaunchContext(BaseModel):
    connection_id: uuid.UUID
    connection_name: str
    external_patient_id: str | None
    external_encounter_id: str | None
    patient_id: uuid.UUID | None  # the linked local patient, if any
    staged_record_id: uuid.UUID | None  # not linked yet: the EHR patient, staged for review
    fhir_user: str | None


def _norm(url: str) -> str:
    return url.strip().rstrip("/").lower()


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


async def _launch_connection(session: AsyncSession, org_id: uuid.UUID, iss: str) -> EhrConnection:
    rows = (
        await session.execute(
            select(EhrConnection).where(
                EhrConnection.organization_id == org_id,
                EhrConnection.auth_type == "smart_app_launch",
                EhrConnection.status == "active",
            )
        )
    ).scalars()
    for conn in rows:
        if _norm(conn.base_url) == _norm(iss):
            return conn
    raise NotFound("This EHR is not configured for SMART App Launch in your organization.")


async def _linked_on_server(
    session: AsyncSession, org_id: uuid.UUID, conn: EhrConnection, external_id: str
) -> uuid.UUID | None:
    """Patient ids belong to the server: a link made through another connection to the same EHR counts."""
    same = (
        await session.execute(select(EhrConnection).where(EhrConnection.organization_id == org_id))
    ).scalars()
    for other in sorted(same, key=lambda c: c.id != conn.id):
        if _norm(other.base_url) == _norm(conn.base_url):
            found = await linked_patient_id(session, org_id, other.id, external_id)
            if found:
                return found
    return None


async def authorize(
    session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID, iss: str, launch: str | None
) -> AuthorizeOut:
    conn = await _launch_connection(session, org_id, iss)
    ctx = await context(session, conn)
    creds = SmartAppLaunchCredentials.model_validate(ctx.credentials)
    try:
        async with http_client(ctx, authenticate=False) as client:
            cfg = await smart_configuration(client)
    except ConnectorError as exc:
        raise AppError(exc.message) from None
    endpoint = cfg.get("authorization_endpoint")
    if not isinstance(endpoint, str) or not endpoint.startswith(("https://", "http://")):
        raise AppError("The EHR's SMART configuration has no authorization endpoint.")
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(32)
    scope = creds.scope if launch else creds.scope.replace("launch ", "launch/patient ", 1)
    params = {
        "response_type": "code",
        "client_id": creds.client_id,
        "redirect_uri": creds.redirect_uri,
        "scope": scope,
        "state": state,
        "aud": conn.base_url,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if launch:
        params["launch"] = launch
    record = {
        "connection_id": str(conn.id),
        "org_id": str(org_id),
        "user_id": str(user_id),
        "verifier": verifier,
        "token_endpoint": str(cfg["token_endpoint"]),
    }
    await get_redis().set(_PREFIX + state, json.dumps(record), ex=STATE_TTL_S)
    sep = "&" if "?" in endpoint else "?"
    return AuthorizeOut(authorize_url=f"{endpoint}{sep}{urlencode(params)}", connection_id=conn.id)


async def callback(
    session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID, code: str, state: str
) -> LaunchContext:
    raw = await get_redis().getdel(_PREFIX + state)  # single use
    if raw is None:
        raise AppError("This sign-in link has expired or was already used. Launch again from the EHR.")
    record: dict[str, Any] = json.loads(raw)
    if record["org_id"] != str(org_id) or record["user_id"] != str(user_id):
        raise AppError("This launch was started by another user. Launch again from the EHR.")
    conn = await session.get(EhrConnection, uuid.UUID(record["connection_id"]))
    if conn is None or conn.organization_id != org_id:
        raise NotFound("Connection not found")
    ctx = await context(session, conn)
    creds = SmartAppLaunchCredentials.model_validate(ctx.credentials)
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": creds.redirect_uri,
        "client_id": creds.client_id,
        "code_verifier": record["verifier"],
    }
    if creds.client_secret:
        data["client_secret"] = creds.client_secret
    try:
        async with http_client(ctx, authenticate=False) as client:
            r = await send(client, "POST", record["token_endpoint"], "Token exchange", data=data)
    except ConnectorError as exc:
        raise AppError(exc.message) from None
    if r.status_code != 200:
        raise AppError(f"The EHR refused the sign-in (HTTP {r.status_code}). Launch again from the EHR.")
    body = r.json() if r.content else {}
    if not isinstance(body, dict) or not body.get("access_token"):
        raise AppError("The EHR returned no access token.")
    patient = body.get("patient")
    encounter = body.get("encounter")
    ext_patient = str(patient)[:64] if isinstance(patient, str | int) and str(patient) else None
    local = await _linked_on_server(session, org_id, conn, ext_patient) if ext_patient else None
    staged = None
    if ext_patient and local is None:
        # Read the patient with the user's own launch token (this call only, never stored), then stage.
        user_ctx = replace(ctx, auth_type="bearer", credentials={"token": str(body["access_token"])})
        try:
            bundle = await connector_for(conn.connector_type, user_ctx).fetch_patient_bundle(
                ext_patient, {"allergies", "conditions", "medications"}
            )
        except ConnectorError as exc:
            raise AppError(f"Signed in, but the patient could not be read: {exc.message}") from None
        staged = (await stage_bundle(session, conn, bundle))[0].id
    return LaunchContext(
        connection_id=conn.id,
        connection_name=conn.name,
        external_patient_id=ext_patient,
        external_encounter_id=str(encounter)[:64] if isinstance(encounter, str | int) else None,
        patient_id=local,
        staged_record_id=staged,
        fhir_user=str(body["fhirUser"])[:200] if isinstance(body.get("fhirUser"), str) else None,
    )
