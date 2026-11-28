# Integration Guide: Universal EHR Integration Engine

The integration engine is a **separate module** (`apps/api/app/integrations/`). It is not
coupled to the AI modules. The clinical core works fully without it. It is the bridge
for integrated mode and hybrid mode. Decision record: [ADR-0007](docs/adr/0007-ehr-canonical-model-and-outbox.md).

## 1. Principles

1. **Canonical model first.** Every external system maps to and from one internal model
   (`integrations/canonical/`). The rest of the app never sees FHIR, HL7 or vendor JSON.
2. **Never trust, always validate.** Inbound data is validated, staged as `external_records`,
   and shown labelled with its source. It enters the local clinical record only through an
   authorized user action or an explicit, admin-approved mapping rule.
3. **Approval-controlled outbound.** Only documents in `approved` status can be synced.
   Approval writes the outbox job in the same transaction.
4. **Discover, don't assume.** Each connection runs capability discovery. Unsupported
   operations are disabled in the UI and the sync policy, and never attempted blindly.
5. **Idempotent and observable.** Every outbound job has an idempotency key. Every attempt
   is logged. Failures are visible on the Integrations dashboard. Nothing fails silently.
6. **EHR down ≠ clinic down.** Sync failures queue and retry. Translation, scribe,
   prescriptions and PDFs keep working (Workflow F).

## 2. Canonical clinical model (`integrations/canonical/`)

Pydantic models that mirror our tables, independent of FHIR:

`CanonicalPatient`, `CanonicalPractitioner`, `CanonicalOrganization`, `CanonicalEncounter`,
`CanonicalObservation`, `CanonicalCondition`, `CanonicalAllergy`, `CanonicalMedicationRequest`
(prescription item), `CanonicalMedicationStatement`, `CanonicalClinicalDocument`
(note, prescription or discharge, with sections, author, approval, version, PDF reference).

Each carries `identifiers[]` (system + value) for cross-system matching and `source`
(`local` or `ehr:<connection_id>`).

## 3. Connector interface

```python
class Connector(Protocol):
    connector_type: ClassVar[str]                       # "fhir_r4", "hl7v2", "rest", "webhook", "custom:<name>"

    async def test_connection(self) -> ConnectionTestResult: ...      # reachability, auth, version
    async def discover_capabilities(self) -> Capabilities: ...        # resources × interactions supported

    # Inbound (only if capabilities allow)
    async def search_patients(self, query: PatientQuery) -> list[CanonicalPatient]: ...
    async def fetch_patient_bundle(self, external_patient_id: str,
                                   include: set[ResourceKind]) -> CanonicalPatientBundle: ...

    # Outbound
    async def push_document(self, doc: CanonicalClinicalDocument,
                            idempotency_key: str) -> PushResult: ...           # returns external_id
    async def push_resource(self, resource: CanonicalResource,
                            idempotency_key: str) -> PushResult: ...

class PushResult(BaseModel):
    status: Literal["created", "updated", "already_exists"]
    external_id: str
    raw_status_code: int | None

class ConnectorError(Exception):
    kind: Literal["transient", "rate_limited", "auth", "validation", "unsupported", "conflict", "not_found"]
```

`transient` and `rate_limited` errors are retried. `auth` pauses the connection and alerts
an admin. `validation`, `unsupported` and `conflict` mark the job `failed_permanent` with an
actionable message.

## 4. Connectors

### 4.1 FHIR R4 connector (Phase 5, first)

- **Library:** `fhir.resources` (R4 models) for validation, plus `httpx` for transport.
- **Discovery:** `GET [base]/metadata` → CapabilityStatement → supported resources and
  interactions (`read`, `search-type`, `create`, `update`, conditional create).
- **Resources (initial):** Patient, Practitioner, Organization, Encounter, Observation,
  Condition, AllergyIntolerance, MedicationRequest, MedicationStatement, Composition,
  DocumentReference.
- **Outbound documents**, chosen by capability:
  1. `Bundle` (type `document`) with `Composition` + referenced resources, if supported.
  2. Otherwise `DocumentReference` with a PDF attachment (base64 or Binary) + `MedicationRequest`s for prescriptions.
- **Idempotency:** each resource carries `identifier` `{system: "urn:clinicalcopilot:<org>:<type>", value: "<id>:v<version>"}`,
  sent as a conditional create (`If-None-Exist: identifier=...`). Where that is unsupported, search first and then create.
- **Patient matching:** identifiers first (MRN, ABHA), then `$match` if supported, then a
  demographic search shown to the user for confirmation. Never auto-link on fuzzy matches.
- **Profiles:** base R4 first. ABDM/NRCeS India profiles are a configurable profile set
  (Phase 5 stretch, needed for ABDM HIP/HIU work).

### 4.2 Authentication

| Method | Use |
|---|---|
| None / Basic / Bearer | Test servers, simple hospital APIs |
| OAuth 2.0 client credentials | Server-to-server |
| **SMART Backend Services** | `private_key_jwt` client assertion → token. For system-level FHIR access. |
| **SMART App Launch** (EHR launch + standalone) | Doctor launches the Copilot from inside the EHR. PKCE, `launch` context → patient/encounter preselected. |
| mTLS | Hospital networks that require it |
| HMAC | Webhooks |

Tokens are cached in Redis until expiry and never logged. Credentials are encrypted in `ehr_connections.credentials_enc`.

### 4.3 REST API connector (Phase 5)

For hospitals with proprietary JSON APIs. Configured declaratively per connection:
endpoints (method, path template), auth, request/response **field mappings**
(`ehr_field_mappings`: canonical path ↔ JSONPath + transform), pagination style and an
error-mapping table. No code needed for common cases.

### 4.4 Webhook connector (Phase 5)

- **Outbound:** events `document.approved`, `prescription.approved`, `discharge.approved`
  (payload = canonical JSON + optional PDF link with a short-lived URL). Signed with
  `X-Signature: sha256=<HMAC>` + `X-Timestamp` (replay window 5 min). Delivered by the outbox with retries.
- **Inbound:** `POST /api/v1/webhooks/inbound/{connection_id}`. Signature verified, payload
  validated against the mapping, then staged.

### 4.5 HL7 v2 connector (Phase 5, after FHIR and REST)

- **Transport:** MLLP over TCP (TLS where supported) via a small listener/sender service
  (`hl7` / `python-hl7` parsing) running as its own container, because hospitals usually
  need a fixed IP and port.
- **Inbound:** ADT^A01/A03/A04/A08 (admit, discharge, register, update) → staged patient/encounter.
- **Outbound:** MDM^T02 (document + PDF), ORU^R01 for observations if needed, RDE^O11 for
  prescriptions where the HIS accepts them.
- Always ACK/NACK, with message control ID idempotency.

### 4.6 Custom connector interface

Implement `Connector` in `integrations/connectors/custom/<name>/` and register it with
`@register_connector("custom:<name>")`. Run the shared connector contract test suite.

### 4.7 Desktop integration agent (later extension)

For legacy HMS with no API: a signed Windows agent on the hospital network that reads
and writes via the HMS database views, file drops or UI automation, and talks to the cloud API
over an outbound-only TLS connection. Designed for later, not part of the MVP.

## 5. Field mapping

`ehr_field_mappings` rows: `(resource_type, direction, canonical_path, external_path, transform, params, required)`.

- Transforms are a fixed, safe library (`date_format`, `code_map`, `concat`, `split_name`,
  `unit_convert`, `default`, `lookup_table`). **No arbitrary code execution.**
- Mappings are versioned. A dry-run endpoint validates a mapping against sample payloads.
- Code maps (e.g. local gender codes → canonical, local drug codes → catalogue) are editable tables.

## 6. Synchronization engine

```
Approve (TX): document.status=approved + synchronization_jobs(pending)   [only if sync_policy=auto_on_approval]
Manual: POST /integrations/{id}/sync (permission sync:approve; document must be approved)

Worker (celery queue "sync"), polls with SELECT ... FOR UPDATE SKIP LOCKED:
  job → connector.capabilities check → map canonical → push(idempotency_key)
      ├─ success → succeeded, external_id saved, audit log
      ├─ transient/rate_limited → failed_retryable, next_attempt_at = backoff(attempt) (1m, 5m, 15m, 1h, 6h…), max 10
      ├─ auth → connection.status=error, jobs paused, admin alerted
      └─ validation/unsupported/conflict → failed_permanent, visible on dashboard with fix guidance
```

**No duplicates:** the idempotency key `{connection}:{doc_type}:{doc_id}:v{version}` is unique
in our DB and sent as a conditional identifier to the EHR. An amendment is a new version, so it
gets a new key and is sent as an update or a new document that references the prior one,
according to the connection's capability.

**No loss:** jobs live in Postgres (not only Redis). Workers crash-safely re-claim stale
`in_progress` jobs after a lease timeout.

## 7. Integrations dashboard (UI)

- Connection list: status, last test, capabilities matrix, queued, failed and succeeded counts (24 h / 7 d).
- Connection setup wizard: type → endpoint → auth → test → discovered capabilities → sync policy → field mappings.
- Jobs table with filters, per-job attempt logs (sanitized), retry and cancel.
- Staged external records review: link to an existing patient, create new, or reject.

## 8. Test EHR (Workflow E)

`infra/compose/docker-compose.test-ehr.yml` runs a **HAPI FHIR R4** server, seeded with
synthetic patients by `infra/scripts/seed_test_ehr.py`. The E2E suite:
1. Creates a FHIR connection → test → capabilities discovered.
2. Searches and imports a patient (staged → linked).
3. Runs a consultation → approves the note → the job succeeds → the Composition/DocumentReference exists on HAPI.
4. Stops HAPI → approves another document → the job goes `failed_retryable`, scribe still works → restarts HAPI → the job succeeds exactly once (**Workflow F**).

### As built (Phase 5)
- CI and Playwright use an in-process fake FHIR R4 server (`apps/api/tests/fakes/fhir_server.py`, also runnable
  as `tests.fakes.fhir_dev_server` with an outage switch), so Workflows E and F run without HAPI. The HAPI
  contract test is opt-in: `HAPI_FHIR_URL=http://127.0.0.1:8096/fhir uv run pytest tests/integration/test_hapi_contract.py`.
- In the E2E outage drill the administrator presses "Retry now" after the EHR is back; without it the backoff
  retries within minutes. Either way the document is created exactly once.
- Implementation decisions (claim function, launch-only SMART connections, linked patients required for
  outbound, subset validation): [ADR-0016](docs/adr/0016-ehr-integration-implementation.md).

## 9. ABDM (future track)

ABDM integration (HIP/HIU, ABHA linking, consent-manager flows) follows its own sandbox
registration and certification process. It is planned as a dedicated connector after Phase 5 and
reuses the canonical model and FHIR R4 connector with the India profile set.
