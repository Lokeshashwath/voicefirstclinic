"""Sync worker throughput against the in-process FHIR server (Phase 6.6). Opt-in: LOAD=1 uv run pytest tests/load"""

from __future__ import annotations

import os
import time

import pytest

from app.integrations import worker
from tests.conftest import Account
from tests.fakes.fhir_server import FhirState, build_fhir_app
from tests.integration.test_ehr_integration import _connect, _import_patient, _mode, _test
from tests.integration.test_history import _signed_rx
from tests.integration.test_prescriptions import _ready_to_sign

pytestmark = pytest.mark.skipif(os.environ.get("LOAD") != "1", reason="load test: set LOAD=1")
JOBS = int(os.environ.get("LOAD_SYNC_JOBS", "40"))


async def test_sync_worker_throughput(doctor: Account) -> None:
    fhir = FhirState()
    from tests.fakes.fhir_server import seed_patient

    seed_patient(fhir)
    await _mode(doctor, "integrated")
    conn = await _connect(doctor, build_fhir_app(fhir), settings={"document_format": "document_reference"})
    await _test(doctor, conn["id"])
    patient_id = await _import_patient(doctor, conn["id"])
    await _ready_to_sign(doctor)
    for _ in range(JOBS):
        await _signed_rx(doctor, patient_id)
    started = time.perf_counter()
    done = 0
    while done < JOBS:
        counts = await worker.run_once(batch=25)
        assert counts.get("failed_retryable", 0) == 0 and counts.get("failed_permanent", 0) == 0, counts
        done += counts.get("succeeded", 0)
    elapsed = time.perf_counter() - started
    per_job_ms = elapsed / JOBS * 1000
    print(
        f"\nsync: {JOBS} jobs in {elapsed:.2f}s = {JOBS / elapsed:.1f} jobs/s, {per_job_ms:.0f} ms/job (one worker)"
    )
    assert (
        fhir.creates == JOBS * 2
    )  # one DocumentReference + one MedicationRequest per prescription, exactly once
