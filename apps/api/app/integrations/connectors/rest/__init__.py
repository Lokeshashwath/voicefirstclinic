"""Declarative REST connector (INTEGRATION_GUIDE.md section 4.3).

Configured per connection, with no code: endpoint templates in ``settings.endpoints`` and field mappings
(``ehr_field_mappings``: resource types ``patient``, ``allergy``, ``condition``, ``medication`` inbound and
``document`` outbound). Path placeholders come from a fixed set and are URL-encoded.
"""

from __future__ import annotations

import re
import time
from typing import Any, ClassVar
from urllib.parse import quote

from pydantic import BaseModel, Field, ValidationError, model_validator

from app.core.db import utcnow
from app.integrations.auth import http_client, send
from app.integrations.canonical import (
    CanonicalAllergy,
    CanonicalClinicalDocument,
    CanonicalCondition,
    CanonicalMedicationStatement,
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
from app.integrations.mapping import MISSING, Rule, apply, get_path

PLACEHOLDERS = frozenset(
    {
        "external_id",
        "identifier_system",
        "identifier_value",
        "given_name",
        "family_name",
        "birth_date",
        "idempotency_key",
    }
)
_PH = re.compile(r"\{([a-z_]+)\}")


class Endpoint(BaseModel):
    method: str = Field(pattern=r"^(GET|POST|PUT)$")
    path: str = Field(min_length=1, max_length=300)
    query: dict[str, str] = Field(default_factory=dict)
    results_path: str | None = None  # where the list is in a search response
    id_path: str = "id"  # where the new id is in a create response

    @model_validator(mode="after")
    def _templates(self) -> Endpoint:
        for template in (self.path, *self.query.values()):
            for name in _PH.findall(template):
                if name not in PLACEHOLDERS:
                    raise ValueError(f"Unknown placeholder {{{name}}}")
        if "://" in self.path or self.path.startswith("//"):
            raise ValueError("Endpoint paths are relative to the connection address")
        return self


class RestSettings(BaseModel):
    endpoints: dict[str, Endpoint] = Field(default_factory=dict)
    idempotency_header: str = Field(default="Idempotency-Key", max_length=60)


KIND_ENDPOINT: dict[str, tuple[str, str]] = {
    "allergies": ("list_allergies", "allergy"),
    "conditions": ("list_conditions", "condition"),
    "medications": ("list_medications", "medication"),
}


def rest_settings(ctx: ConnectionContext) -> RestSettings:
    try:
        return RestSettings.model_validate(
            {k: v for k, v in ctx.settings.items() if k in ("endpoints", "idempotency_header")}
        )
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})
        raise ConnectorError(
            "validation", f"The REST endpoint settings are invalid: {', '.join(fields)}"
        ) from None


def rules_for(ctx: ConnectionContext, resource_type: str, direction: str) -> list[Rule]:
    raw = ctx.settings.get("_mappings", {}).get(resource_type, {}).get(direction, [])
    return [Rule.model_validate(r) for r in raw]


class RestConnector:
    connector_type: ClassVar[str] = "rest"

    def __init__(self, ctx: ConnectionContext) -> None:
        self.ctx = ctx
        self.cfg = rest_settings(ctx)

    @staticmethod
    def _render(template: str, values: dict[str, Any]) -> str:
        return _PH.sub(lambda m: quote(str(values.get(m.group(1), "")), safe=""), template)

    async def _call(
        self, name: str, values: dict[str, Any], body: Any = None, headers: dict[str, str] | None = None
    ) -> tuple[Any, int, Endpoint]:
        ep = self.cfg.endpoints.get(name)
        if ep is None:
            raise InboundUnsupported(name.replace("_", " "))
        path = self._render(ep.path, values).lstrip("/")
        params = {k: self._render(v, values) for k, v in ep.query.items()}
        params = {k: v for k, v in params.items() if v}
        async with http_client(self.ctx) as client:
            r = await send(client, ep.method, path, name, params=params or None, json=body, headers=headers)
        if r.status_code not in (200, 201):
            raise error_for_response(r, name.replace("_", " "))
        try:
            data = r.json() if r.content else {}
        except ValueError:
            raise ConnectorError("validation", f"{name}: the response is not JSON") from None
        return data, r.status_code, ep

    async def test_connection(self) -> ConnectionTestResult:
        started = time.monotonic()
        try:
            await self._call("test", {})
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
            message="Connected. The test endpoint answered.",
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    async def discover_capabilities(self) -> Capabilities:
        eps = self.cfg.endpoints
        resources: dict[str, list[str]] = {}
        if "search_patients" in eps:
            resources.setdefault("patient", []).append("search-type")
        if "get_patient" in eps:
            resources.setdefault("patient", []).append("read")
        for ep_name, rtype in KIND_ENDPOINT.values():
            if ep_name in eps:
                resources[rtype] = ["search-type"]
        if "push_document" in eps:
            resources["document"] = ["create"]
        return Capabilities(
            resources=resources,
            inbound_patients=bool(
                "search_patients" in eps
                and "get_patient" in eps
                and rules_for(self.ctx, "patient", "inbound")
            ),
            outbound_documents=bool("push_document" in eps and rules_for(self.ctx, "document", "outbound")),
            discovered_at=utcnow().isoformat(),
        )

    def _patient(self, raw: dict[str, Any]) -> CanonicalPatient:
        data, errors = apply(rules_for(self.ctx, "patient", "inbound"), raw, direction="inbound")
        if errors:
            raise ValueError("; ".join(errors))
        data["source"] = f"ehr:{self.ctx.connection_id}"
        return CanonicalPatient.model_validate(data)

    @staticmethod
    def _items(data: Any, ep: Endpoint) -> list[dict[str, Any]]:
        items = get_path(data, ep.results_path) if ep.results_path else data
        if items is MISSING or not isinstance(items, list):
            raise ConnectorError("validation", "The search response has no result list")
        return [i for i in items if isinstance(i, dict)]

    async def search_patients(self, query: PatientQuery) -> list[CanonicalPatient]:
        values = {
            "identifier_system": query.identifier.system if query.identifier else "",
            "identifier_value": query.identifier.value if query.identifier else "",
            "given_name": query.given_name or "",
            "family_name": query.family_name or "",
            "birth_date": query.birth_date.isoformat() if query.birth_date else "",
        }
        data, _, ep = await self._call("search_patients", values)
        out = []
        for raw in self._items(data, ep)[: query.limit]:
            try:
                out.append(self._patient(raw))
            except (ValueError, ValidationError):
                continue  # invalid inbound patients are not offered for import
        return out

    async def fetch_patient_bundle(
        self, external_patient_id: str, include: set[ResourceKind]
    ) -> CanonicalPatientBundle:
        data, _, _ = await self._call("get_patient", {"external_id": external_patient_id})
        try:
            patient = self._patient(data if isinstance(data, dict) else {})
        except (ValueError, ValidationError):
            raise ConnectorError(
                "validation", "The EHR patient failed validation against the patient mapping"
            ) from None
        bundle = CanonicalPatientBundle(patient=patient)
        models: dict[str, type[BaseModel]] = {
            "allergy": CanonicalAllergy,
            "condition": CanonicalCondition,
            "medication": CanonicalMedicationStatement,
        }
        targets: dict[str, list[Any]] = {
            "allergy": bundle.allergies,
            "condition": bundle.conditions,
            "medication": bundle.medications,
        }
        for kind in sorted(include):
            if kind not in KIND_ENDPOINT or KIND_ENDPOINT[kind][0] not in self.cfg.endpoints:
                continue
            ep_name, rtype = KIND_ENDPOINT[kind]
            rows, _, ep = await self._call(ep_name, {"external_id": external_patient_id})
            rules = rules_for(self.ctx, rtype, "inbound")
            for raw in self._items(rows, ep):
                mapped, errors = apply(rules, raw, direction="inbound")
                mapped["source"] = f"ehr:{self.ctx.connection_id}"
                try:
                    if errors:
                        raise ValueError("; ".join(errors))
                    targets[rtype].append(models[rtype].model_validate(mapped))
                except (ValueError, ValidationError):
                    bundle.rejected += 1
        return bundle

    async def push_document(
        self, doc: CanonicalClinicalDocument, idempotency_key: str, patient_external_id: str | None
    ) -> PushResult:
        rules = rules_for(self.ctx, "document", "outbound")
        if not rules:
            raise ConnectorError("unsupported", "No outbound document mapping is configured")
        source = doc.model_dump(mode="json")
        source["patient_external_id"] = patient_external_id
        source["idempotency_key"] = idempotency_key
        body, errors = apply(rules, source, direction="outbound")
        if errors:
            raise ConnectorError("validation", "The document mapping failed: " + "; ".join(errors)[:250])
        headers = {self.cfg.idempotency_header: idempotency_key}
        values = {"external_id": patient_external_id or "", "idempotency_key": idempotency_key}
        data, status, ep = await self._call("push_document", values, body, headers)
        ext = get_path(data, ep.id_path) if isinstance(data, dict) else MISSING
        if ext is MISSING or ext in (None, ""):
            raise ConnectorError("validation", f"The create response has no {ep.id_path}")
        return PushResult(
            status="created" if status == 201 else "already_exists",
            external_id=str(ext),
            external_resource_type="document",
            raw_status_code=status,
        )


@register_connector("rest")
def _factory(ctx: ConnectionContext) -> RestConnector:
    return RestConnector(ctx)
