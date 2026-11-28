"""FHIR R4 connector (INTEGRATION_GUIDE.md section 4.1).

Discovery from the CapabilityStatement decides what is attempted. Outbound documents go as a Composition
document Bundle when the server accepts one, otherwise as a DocumentReference with the PDF, plus one
MedicationRequest per prescription item. Every resource carries our identifier and is sent as a conditional
create (``If-None-Exist``), or searched first where conditional create is unsupported, so a replay never
creates a second remote resource.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, ClassVar

import httpx

from app.core.db import utcnow
from app.integrations.auth import http_client, send, smart_configuration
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
from app.integrations.connectors.fhir import resources as fr

FHIR_JSON = "application/fhir+json"
_KIND_QUERIES: dict[ResourceKind, list[str]] = {
    "allergies": ["AllergyIntolerance"],
    "conditions": ["Condition"],
    "medications": ["MedicationStatement", "MedicationRequest"],
    "observations": ["Observation"],
    "encounters": ["Encounter"],
}
MAX_PAGES = 5


def parse_capabilities(statement: dict[str, Any]) -> Capabilities:
    if statement.get("resourceType") != "CapabilityStatement":
        raise ConnectorError("validation", "The server did not return a CapabilityStatement")
    version = str(statement.get("fhirVersion", ""))
    if not version.startswith("4.0"):
        raise ConnectorError("unsupported", f"FHIR version {version or 'unknown'} is not R4 (4.0.x)")
    resources: dict[str, list[str]] = {}
    conditional: list[str] = []
    operations: list[str] = []
    for rest in statement.get("rest", []) or []:
        if rest.get("mode") != "server":
            continue
        for op in rest.get("operation", []) or []:
            if op.get("name"):
                operations.append(str(op["name"]).lstrip("$"))
        for res in rest.get("resource", []) or []:
            rtype = res.get("type")
            if not isinstance(rtype, str):
                continue
            resources[rtype] = sorted(
                {str(i.get("code")) for i in res.get("interaction", []) or [] if i.get("code")}
            )
            if res.get("conditionalCreate"):
                conditional.append(rtype)
            for op in res.get("operation", []) or []:
                if op.get("name"):
                    operations.append(f"{rtype}/${str(op['name']).lstrip('$')}")
    caps = Capabilities(
        resources=resources,
        conditional_create=sorted(conditional),
        operations=sorted(set(operations)),
        discovered_at=utcnow().isoformat(),
    )
    caps.document_bundle = caps.supports("Bundle", "create") and "Composition" in resources
    caps.inbound_patients = caps.supports("Patient", "read") and caps.supports("Patient", "search-type")
    caps.outbound_documents = caps.document_bundle or caps.supports("DocumentReference", "create")
    return caps


class FhirR4Connector:
    connector_type: ClassVar[str] = "fhir_r4"

    def __init__(self, ctx: ConnectionContext) -> None:
        self.ctx = ctx

    # --- discovery ---------------------------------------------------------------------------------

    async def _metadata(self, client: httpx.AsyncClient) -> dict[str, Any]:
        r = await send(client, "GET", "metadata", "Capability discovery")
        if r.status_code != 200:
            raise error_for_response(r, "Capability discovery")
        try:
            data = r.json()
        except ValueError:
            raise ConnectorError("validation", "The metadata response is not JSON") from None
        if not isinstance(data, dict):
            raise ConnectorError("validation", "The metadata response is not a CapabilityStatement")
        return data

    async def test_connection(self) -> ConnectionTestResult:
        started = time.monotonic()
        launch_only = self.ctx.auth_type == "smart_app_launch"
        try:
            async with http_client(self.ctx, accept=FHIR_JSON, authenticate=not launch_only) as client:
                meta = await self._metadata(client)
                caps = parse_capabilities(meta)
                if launch_only:  # user tokens come from the launch; check the server can do SMART instead
                    await smart_configuration(client)
                elif caps.supports(
                    "Patient", "search-type"
                ):  # metadata is often public: prove the credentials too
                    r = await send(
                        client,
                        "GET",
                        "Patient",
                        "Authenticated request",
                        params={"_count": "1", "_summary": "count"},
                    )
                    if r.status_code in (401, 403):
                        raise ConnectorError("auth", f"Authenticated request failed: HTTP {r.status_code}")
                    if r.status_code >= 400:
                        raise error_for_response(r, "Authenticated request")
        except ConnectorError as exc:
            return ConnectionTestResult(
                ok=False,
                reachable=exc.kind not in ("transient",),
                authenticated=exc.kind not in ("auth", "transient"),
                message=exc.message,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        raw_software = meta.get("software")
        software: dict[str, Any] = raw_software if isinstance(raw_software, dict) else {}
        return ConnectionTestResult(
            ok=True,
            reachable=True,
            authenticated=True,
            version=str(meta.get("fhirVersion")),
            software=" ".join(str(software.get(k, "")) for k in ("name", "version")).strip() or None,
            message=(
                "Connected. FHIR R4 server reachable and SMART App Launch is configured."
                if launch_only
                else "Connected. FHIR R4 server reachable and credentials accepted."
            ),
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    async def discover_capabilities(self) -> Capabilities:
        launch_only = self.ctx.auth_type == "smart_app_launch"
        async with http_client(self.ctx, accept=FHIR_JSON, authenticate=not launch_only) as client:
            caps = parse_capabilities(await self._metadata(client))
        if launch_only:  # no background token: launch only, never sync or search from here
            caps.inbound_patients = caps.outbound_documents = caps.document_bundle = False
            caps.operations = sorted({*caps.operations, "smart_app_launch"})
        return caps

    # --- inbound -----------------------------------------------------------------------------------

    async def _search(
        self, client: httpx.AsyncClient, rtype: str, params: dict[str, str], action: str
    ) -> list[dict[str, Any]]:
        resources: list[dict[str, Any]] = []
        r = await send(client, "GET", rtype, action, params=params)
        for _ in range(MAX_PAGES):
            if r.status_code != 200:
                raise error_for_response(r, action)
            bundle = r.json()
            if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle":
                raise ConnectorError("validation", f"{action}: the response is not a Bundle")
            for entry in bundle.get("entry", []) or []:
                res = entry.get("resource") if isinstance(entry, dict) else None
                if isinstance(res, dict) and res.get("resourceType") == rtype:
                    resources.append(res)
            nxt = next(
                (link.get("url") for link in bundle.get("link", []) or [] if link.get("relation") == "next"),
                None,
            )
            if not nxt or not str(nxt).startswith(self.ctx.base_url.rstrip("/")):
                break  # never follow a paging link to another host
            r = await send(client, "GET", str(nxt), action)
        return resources

    async def search_patients(self, query: PatientQuery) -> list[CanonicalPatient]:
        caps = self.ctx.capabilities
        if not caps.supports("Patient", "search-type"):
            raise InboundUnsupported("patient search")
        params: dict[str, str] = {"_count": str(query.limit)}
        if query.identifier:
            params["identifier"] = f"{query.identifier.system}|{query.identifier.value}"
        else:
            if query.family_name:
                params["family"] = query.family_name
            if query.given_name:
                params["given"] = query.given_name
            if query.birth_date:
                params["birthdate"] = query.birth_date.isoformat()
            if len(params) == 1:
                raise ConnectorError("validation", "Give an identifier, or a name and/or date of birth")
        async with http_client(self.ctx, accept=FHIR_JSON) as client:
            raws = await self._search(client, "Patient", params, "Patient search")
        out: list[CanonicalPatient] = []
        for raw in raws[: query.limit]:
            try:
                out.append(fr.patient_from_fhir(raw, str(self.ctx.connection_id)))
            except (ValueError, TypeError):
                continue  # invalid inbound patients are not offered for import
        return out

    async def fetch_patient_bundle(
        self, external_patient_id: str, include: set[ResourceKind]
    ) -> CanonicalPatientBundle:
        caps = self.ctx.capabilities
        if not caps.supports("Patient", "read"):
            raise InboundUnsupported("reading patients")
        if (
            not external_patient_id.replace("-", "").replace(".", "").isalnum()
            or len(external_patient_id) > 64
        ):
            raise ConnectorError("validation", "Invalid external patient id")
        conn = str(self.ctx.connection_id)
        async with http_client(self.ctx, accept=FHIR_JSON) as client:
            r = await send(client, "GET", f"Patient/{external_patient_id}", "Patient read")
            if r.status_code != 200:
                raise error_for_response(r, "Patient read")
            try:
                patient = fr.patient_from_fhir(r.json(), conn)
            except (ValueError, TypeError) as exc:
                raise ConnectorError(
                    "validation", f"The EHR patient failed validation ({fr.validation_reason(exc)})"
                ) from None
            bundle = CanonicalPatientBundle(patient=patient)
            mappers: dict[str, tuple[str, Callable[[dict[str, Any], str], Any]]] = {
                "AllergyIntolerance": ("allergies", fr.allergy_from_fhir),
                "Condition": ("conditions", fr.condition_from_fhir),
                "MedicationStatement": ("medications", fr.medication_from_fhir),
                "MedicationRequest": ("medications", fr.medication_from_fhir),
                "Observation": ("observations", fr.observation_from_fhir),
                "Encounter": ("encounters", fr.encounter_from_fhir),
            }
            for kind in sorted(include):
                for rtype in _KIND_QUERIES[kind]:
                    if not caps.supports(rtype, "search-type"):
                        continue
                    raws = await self._search(
                        client, rtype, {"patient": external_patient_id, "_count": "100"}, f"{rtype} search"
                    )
                    field, mapper = mappers[rtype]
                    for raw in raws:
                        try:
                            getattr(bundle, field).append(mapper(raw, conn))
                        except (ValueError, TypeError):
                            bundle.rejected += 1
        return bundle

    # --- outbound ----------------------------------------------------------------------------------

    async def _conditional_create(
        self, client: httpx.AsyncClient, resource: dict[str, Any], system: str, value: str
    ) -> tuple[str, str, int]:
        """Create once. Returns (status, id, http status). A replay finds the existing resource."""
        rtype = str(resource["resourceType"])
        caps = self.ctx.capabilities
        if not caps.supports(rtype, "create"):
            raise ConnectorError("unsupported", f"The EHR does not accept {rtype} create")
        token = f"identifier={system}|{value}"
        headers = {"Content-Type": FHIR_JSON, "Prefer": "return=minimal"}
        if rtype in caps.conditional_create:
            headers["If-None-Exist"] = token
        elif caps.supports(rtype, "search-type"):
            found = await self._search(
                client, rtype, {"identifier": f"{system}|{value}", "_elements": "id"}, f"{rtype} lookup"
            )
            if found:
                return "already_exists", str(found[0]["id"]), 200
        else:
            raise ConnectorError(
                "unsupported",
                f"The EHR supports neither conditional create nor search for {rtype}, "
                "so duplicates cannot be prevented",
            )
        r = await send(client, "POST", rtype, f"{rtype} create", json=resource, headers=headers)
        if r.status_code not in (200, 201):
            raise error_for_response(r, f"{rtype} create")
        rid = _resource_id(r, rtype)
        return ("created" if r.status_code == 201 else "already_exists"), rid, r.status_code

    async def push_document(
        self, doc: CanonicalClinicalDocument, idempotency_key: str, patient_external_id: str | None
    ) -> PushResult:
        caps = self.ctx.capabilities
        if not caps.outbound_documents:
            raise ConnectorError(
                "unsupported", "The EHR accepts neither document Bundles nor DocumentReference"
            )
        if not patient_external_id:
            raise ConnectorError(
                "validation",
                "The patient is not linked to this EHR. Import or link the patient first, then retry.",
            )
        org = str(self.ctx.organization_id)
        key_value = f"{doc.local_id}:v{doc.version}"
        system = fr.identifier_system(org, doc.doc_type)
        patient_ref = f"Patient/{patient_external_id}"
        fmt = str(self.ctx.settings.get("document_format", "auto"))
        use_bundle = caps.document_bundle and fmt in ("auto", "composition_bundle")
        if fmt == "composition_bundle" and not caps.document_bundle:
            raise ConnectorError(
                "unsupported", "This connection is set to Composition bundles, which the EHR does not accept"
            )
        requests = 0
        async with http_client(self.ctx, accept=FHIR_JSON) as client:
            if use_bundle:
                resource = fr.composition_bundle(doc, org, key_value, patient_ref, self.ctx.base_url)
            else:
                try:
                    resource = fr.document_reference(doc, org, key_value, patient_ref)
                except ValueError as exc:
                    raise ConnectorError("validation", str(exc)) from None
            status, rid, code = await self._conditional_create(client, resource, system, key_value)
            requests += 1
            if doc.doc_type == "prescription" and caps.supports("MedicationRequest", "create"):
                item_system = fr.identifier_system(org, "prescription_item")
                for item in doc.medication_requests:
                    mr = fr.medication_request(item, doc, org, key_value, patient_ref)
                    await self._conditional_create(client, mr, item_system, f"{key_value}:{item.item_id}")
                    requests += 1
        return PushResult(
            status=status,
            external_id=f"{resource['resourceType']}/{rid}",
            external_resource_type=str(resource["resourceType"]),
            raw_status_code=code,
            requests=requests,
        )


def _resource_id(r: httpx.Response, rtype: str) -> str:
    location = r.headers.get("Location") or r.headers.get("Content-Location") or ""
    parts = location.split("/")
    if rtype in parts:
        i = parts.index(rtype)
        if i + 1 < len(parts) and parts[i + 1]:
            return parts[i + 1]
    try:
        body = r.json()
    except ValueError:
        body = None
    if isinstance(body, dict) and body.get("id"):
        return str(body["id"])
    raise ConnectorError("validation", f"The EHR did not return the id of the new {rtype}")


@register_connector("fhir_r4")
def _factory(ctx: ConnectionContext) -> FhirR4Connector:
    return FhirR4Connector(ctx)
