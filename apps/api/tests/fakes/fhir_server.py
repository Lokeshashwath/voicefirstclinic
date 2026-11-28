"""A small FHIR R4 server for contract tests: just enough of the HAPI behaviour we rely on.

- ``GET /metadata`` CapabilityStatement (configurable resources and conditional create).
- Search by ``identifier=system|value``, ``patient=``, ``family``/``given``/``birthdate``; read by id.
- ``POST /<type>`` with ``If-None-Exist: identifier=system|value``: 201 Created, or 200 when it already exists.
- Switches: ``down`` (503 for everything: the outage drill), ``require_token`` (401 without the bearer token).
All data is synthetic.
"""

from __future__ import annotations

import base64
import hashlib
import itertools
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

ALL_TYPES = (
    "Patient", "AllergyIntolerance", "Condition", "MedicationStatement", "MedicationRequest", "Observation",
    "Encounter", "DocumentReference", "Composition", "Bundle",
)  # fmt: skip


@dataclass
class FhirState:
    resources: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    down: bool = False
    require_token: str | None = None
    conditional_create: bool = True
    types: tuple[str, ...] = ALL_TYPES
    creates: int = 0  # successful 201s, to prove "exactly once"
    # SMART App Launch: launch token -> patient id; issued codes -> (PKCE challenge, patient id, redirect)
    launches: dict[str, str] = field(default_factory=dict)
    codes: dict[str, tuple[str, str | None, str]] = field(default_factory=dict)
    requests: int = 0
    _ids: itertools.count[int] = field(default_factory=lambda: itertools.count(1000))

    def add(self, resource: dict[str, Any]) -> dict[str, Any]:
        rtype = resource["resourceType"]
        rid = str(resource.get("id") or next(self._ids))
        resource = {**resource, "id": rid}
        self.resources.setdefault(rtype, {})[rid] = resource
        return resource

    def all(self, rtype: str) -> list[dict[str, Any]]:
        return list(self.resources.get(rtype, {}).values())


def _identifiers(res: dict[str, Any]) -> list[dict[str, Any]]:
    ident = res.get("identifier")
    if isinstance(ident, dict):
        return [ident]
    return ident if isinstance(ident, list) else []


def _match_identifier(res: dict[str, Any], token: str) -> bool:
    system, _, value = token.partition("|")
    return any(i.get("system") == system and i.get("value") == value for i in _identifiers(res))


def _bundle(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "resourceType": "Bundle",
        "type": "searchset",
        "total": len(entries),
        "entry": [{"resource": e} for e in entries],
    }


def build_fhir_app(state: FhirState) -> FastAPI:
    app = FastAPI()

    @app.middleware("http")
    async def gate(request: Request, call_next: Any) -> Response:
        state.requests += 1
        if state.down:
            return JSONResponse({"resourceType": "OperationOutcome"}, status_code=503)
        authorized = request.headers.get("authorization") == f"Bearer {state.require_token}"
        if state.require_token and not authorized and request.url.path.rstrip("/") != "/metadata":
            return JSONResponse({"resourceType": "OperationOutcome"}, status_code=401)
        response: Response = await call_next(request)
        return response

    @app.get("/.well-known/smart-configuration")
    async def smart_configuration(request: Request) -> dict[str, Any]:
        base = str(request.url).split("/.well-known", 1)[0]  # keeps any mount path (e.g. /fhir)
        return {
            "authorization_endpoint": f"{base}/auth/authorize",
            "token_endpoint": f"{base}/auth/token",
            "capabilities": ["launch-ehr", "launch-standalone", "context-ehr-patient", "client-public"],
            "code_challenge_methods_supported": ["S256"],
        }

    @app.get("/auth/authorize")
    async def smart_authorize(request: Request) -> Response:
        """Auto-approves (synthetic test server): redirects back with a code bound to the PKCE challenge."""
        q = request.query_params
        if q.get("code_challenge_method") != "S256" or not q.get("code_challenge"):
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        patient = state.launches.get(
            q.get("launch", ""), next(iter(state.resources.get("Patient", {})), None)
        )
        code = f"code-{next(state._ids)}"
        state.codes[code] = (q["code_challenge"], patient, q["redirect_uri"])
        sep = "&" if "?" in q["redirect_uri"] else "?"
        return Response(
            status_code=302, headers={"Location": f"{q['redirect_uri']}{sep}code={code}&state={q['state']}"}
        )

    @app.post("/auth/token")
    async def smart_token(request: Request) -> Response:
        form = await request.form()
        entry = state.codes.pop(str(form.get("code", "")), None)
        if entry is None:
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        challenge, patient, redirect = entry
        verifier = str(form.get("code_verifier", ""))
        digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        if digest != challenge or form.get("redirect_uri") != redirect:
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        token = f"user-token-{next(state._ids)}"
        return JSONResponse(
            {
                "access_token": token,
                "token_type": "Bearer",
                "expires_in": 300,
                "patient": patient,
                "scope": "launch patient/*.read",
            }
        )

    @app.get("/metadata")
    async def metadata() -> dict[str, Any]:
        interactions = [{"code": c} for c in ("read", "search-type", "create")]
        return {
            "resourceType": "CapabilityStatement",
            "status": "active",
            "fhirVersion": "4.0.1",
            "software": {"name": "Fake FHIR", "version": "1.0"},
            "rest": [
                {
                    "mode": "server",
                    "resource": [
                        {
                            "type": t,
                            "interaction": interactions,
                            "conditionalCreate": state.conditional_create,
                        }
                        for t in state.types
                    ],
                }
            ],
        }

    @app.get("/{rtype}")
    async def search(rtype: str, request: Request) -> Response:
        if rtype not in state.types:
            return JSONResponse({"resourceType": "OperationOutcome"}, status_code=404)
        q = request.query_params
        rows = state.all(rtype)
        if "identifier" in q:
            rows = [r for r in rows if _match_identifier(r, q["identifier"])]
        if "patient" in q:
            ref = f"Patient/{q['patient']}"
            rows = [r for r in rows if (r.get("patient") or r.get("subject") or {}).get("reference") == ref]
        if "family" in q:
            rows = [
                r
                for r in rows
                if any(n.get("family", "").lower().startswith(q["family"].lower()) for n in r.get("name", []))
            ]
        if "given" in q:
            rows = [
                r
                for r in rows
                if any(
                    any(g.lower().startswith(q["given"].lower()) for g in n.get("given", []))
                    for n in r.get("name", [])
                )
            ]
        if "birthdate" in q:
            rows = [r for r in rows if r.get("birthDate") == q["birthdate"]]
        if q.get("_summary") == "count":
            return JSONResponse({"resourceType": "Bundle", "type": "searchset", "total": len(rows)})
        return JSONResponse(_bundle(rows), media_type="application/fhir+json")

    @app.get("/{rtype}/{rid}")
    async def read(rtype: str, rid: str) -> Response:
        res = state.resources.get(rtype, {}).get(rid)
        if res is None:
            return JSONResponse({"resourceType": "OperationOutcome"}, status_code=404)
        return JSONResponse(res, media_type="application/fhir+json")

    @app.post("/{rtype}")
    async def create(rtype: str, request: Request) -> Response:
        if rtype not in state.types:
            return JSONResponse({"resourceType": "OperationOutcome"}, status_code=404)
        body = await request.json()
        if not isinstance(body, dict) or body.get("resourceType") != rtype:
            return JSONResponse(
                {"resourceType": "OperationOutcome", "issue": [{"code": "invalid"}]}, status_code=400
            )
        cond = request.headers.get("if-none-exist")
        if cond and state.conditional_create:
            token = cond.removeprefix("identifier=")
            existing = [r for r in state.all(rtype) if _match_identifier(r, token)]
            if existing:
                return Response(
                    status_code=200, headers={"Location": f"/{rtype}/{existing[0]['id']}/_history/1"}
                )
        res = state.add(body)
        state.creates += 1
        return Response(status_code=201, headers={"Location": f"/{rtype}/{res['id']}/_history/1"})

    return app


def seed_patient(
    state: FhirState, *, given: str = "Meera", family: str = "Synthetic", mrn: str = "H-1042"
) -> str:
    p = state.add(
        {
            "resourceType": "Patient",
            "identifier": [{"system": "urn:hospital:mrn", "value": mrn}],
            "name": [{"use": "official", "family": family, "given": [given]}],
            "gender": "female",
            "birthDate": "1979-06-12",
        }
    )
    pid = p["id"]
    ref = {"reference": f"Patient/{pid}"}
    state.add(
        {
            "resourceType": "AllergyIntolerance",
            "patient": ref,
            "code": {"text": "Penicillin"},
            "clinicalStatus": {"coding": [{"code": "active"}]},
            "verificationStatus": {"coding": [{"code": "confirmed"}]},
            "reaction": [{"manifestation": [{"text": "Hives"}], "severity": "moderate"}],
        }
    )
    state.add(
        {
            "resourceType": "Condition",
            "subject": ref,
            "code": {
                "coding": [
                    {
                        "system": "http://snomed.info/sct",
                        "code": "44054006",
                        "display": "Type 2 diabetes mellitus",
                    }
                ]
            },
            "clinicalStatus": {"coding": [{"code": "active"}]},
        }
    )
    state.add(
        {
            "resourceType": "MedicationStatement",
            "subject": ref,
            "status": "active",
            "medicationCodeableConcept": {"text": "Metformin 500 mg tablet"},
            "dosage": [{"text": "1 tablet twice daily"}],
        }
    )
    # Malformed: no code. Must be rejected and counted, never imported.
    state.add(
        {"resourceType": "Condition", "subject": ref, "clinicalStatus": {"coding": [{"code": "active"}]}}
    )
    return pid
