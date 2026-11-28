"""The fake FHIR R4 server as a process, for the browser E2E (Workflows E and F) and local trials.

    uv run uvicorn tests.fakes.fhir_dev_server:app --host 127.0.0.1 --port 8095

Seeded with one synthetic patient (family name "Synthetic"). ``POST /_drill/down`` and ``/_drill/up`` simulate
an outage; ``GET /_drill/stats`` reports what was stored. Test tooling only: never deployed.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from tests.fakes.fhir_server import FhirState, build_fhir_app, seed_patient

state = FhirState()
seed_patient(state)
fhir = build_fhir_app(state)

app = FastAPI(title="Fake FHIR R4 (synthetic, test only)")


@app.post("/_drill/down")
async def down() -> dict[str, bool]:
    state.down = True
    return {"down": True}


@app.post("/_drill/up")
async def up() -> dict[str, bool]:
    state.down = False
    return {"down": False}


@app.get("/_drill/stats")
async def stats() -> dict[str, Any]:
    return {
        "down": state.down,
        "creates": state.creates,
        "documents": len(state.all("Bundle")) + len(state.all("DocumentReference")),
        "medication_requests": len(state.all("MedicationRequest")),
    }


app.mount("/fhir", fhir)
