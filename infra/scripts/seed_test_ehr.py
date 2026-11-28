"""Seed a test FHIR R4 server (HAPI) with synthetic patients. Standard library only.

    python infra/scripts/seed_test_ehr.py --fhir http://127.0.0.1:8096/fhir

Idempotent: each resource is created conditionally on its identifier, so running it twice adds nothing.
Refuses anything other than a local address: this script must never write to a real hospital system.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from urllib.parse import urlparse

SYSTEM = "urn:test-ehr:mrn"
PATIENTS = [
    {"mrn": "H-1042", "given": "Meera", "family": "Synthetic", "gender": "female", "birthDate": "1979-06-12",
     "allergy": "Penicillin", "condition": ("44054006", "Type 2 diabetes mellitus"), "medication": "Metformin 500 mg tablet"},
    {"mrn": "H-1043", "given": "Arjun", "family": "Testpatient", "gender": "male", "birthDate": "1965-01-30",
     "allergy": "Sulfonamides", "condition": ("38341003", "Hypertensive disorder"), "medication": "Amlodipine 5 mg tablet"},
    {"mrn": "H-1044", "given": "Fatima", "family": "Example", "gender": "female", "birthDate": "1990-09-05",
     "allergy": None, "condition": ("195967001", "Asthma"), "medication": "Salbutamol 100 mcg inhaler"},
]  # fmt: skip


def _request(base: str, method: str, path: str, body: dict[str, object] | None = None, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{base}/{path}", data=data, method=method)  # noqa: S310 (local test server)
    req.add_header("Content-Type", "application/fhir+json")
    req.add_header("Accept", "application/fhir+json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
        return resp.status, dict(resp.headers), resp.read()


def create(base: str, resource: dict[str, object], identifier: str) -> str:
    rtype = str(resource["resourceType"])
    status, headers, _ = _request(base, "POST", rtype, resource, {"If-None-Exist": f"identifier={identifier}"})
    location = headers.get("Location") or headers.get("Content-Location") or ""
    parts = location.split("/")
    rid = parts[parts.index(rtype) + 1] if rtype in parts else "?"
    print(f"{'created' if status == 201 else 'exists '} {rtype}/{rid}")
    return rid


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fhir", default="http://127.0.0.1:8096/fhir")
    base = parser.parse_args().fhir.rstrip("/")
    host = urlparse(base).hostname or ""
    if host not in ("127.0.0.1", "localhost", "hapi-fhir") and not host.endswith(".test"):
        print("Refusing: the seed script only writes to a local test server.", file=sys.stderr)
        return 2
    for p in PATIENTS:
        mrn = str(p["mrn"])
        pid = create(base, {
            "resourceType": "Patient",
            "identifier": [{"system": SYSTEM, "value": mrn}],
            "name": [{"use": "official", "family": p["family"], "given": [p["given"]]}],
            "gender": p["gender"], "birthDate": p["birthDate"],
        }, f"{SYSTEM}|{mrn}")
        ref = {"reference": f"Patient/{pid}"}
        if p["allergy"]:
            create(base, {
                "resourceType": "AllergyIntolerance", "identifier": [{"system": SYSTEM, "value": f"{mrn}-AL1"}], "patient": ref,
                "code": {"text": p["allergy"]}, "clinicalStatus": {"coding": [{"code": "active"}]},
                "verificationStatus": {"coding": [{"code": "confirmed"}]},
            }, f"{SYSTEM}|{mrn}-AL1")
        code, display = p["condition"]  # type: ignore[misc]
        create(base, {
            "resourceType": "Condition", "identifier": [{"system": SYSTEM, "value": f"{mrn}-C1"}], "subject": ref,
            "code": {"coding": [{"system": "http://snomed.info/sct", "code": code, "display": display}]},
            "clinicalStatus": {"coding": [{"code": "active"}]},
        }, f"{SYSTEM}|{mrn}-C1")
        create(base, {
            "resourceType": "MedicationStatement", "identifier": [{"system": SYSTEM, "value": f"{mrn}-M1"}], "subject": ref,
            "status": "active", "medicationCodeableConcept": {"text": p["medication"]},
        }, f"{SYSTEM}|{mrn}-M1")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
