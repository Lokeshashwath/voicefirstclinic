# Testing Strategy

## 1. Test pyramid

| Layer | Tooling | Location | Runs |
|---|---|---|---|
| Backend unit | pytest | `apps/api/tests/unit` | every PR |
| Backend integration (real Postgres + Redis) | pytest + httpx AsyncClient, CI service containers | `apps/api/tests/integration` | every PR |
| Security | pytest | `apps/api/tests/security` | every PR |
| AI output validation | pytest + eval harness | `apps/api/tests/ai_validation` | every PR (mocks + recorded fixtures); nightly/on demand live (`RUN_LIVE_AI_TESTS=1`) |
| Adapter contract tests | pytest, parametrized over adapters | `apps/api/tests/ai_validation/contracts` | every PR (recorded), live on demand |
| Connector contract tests | pytest against HAPI / mock REST / HL7 peer | `apps/api/tests/integration/connectors` | every PR (Phase 5+) |
| Frontend component | Vitest + Testing Library | `apps/web/src/**/*.test.tsx` | every PR |
| End-to-end | Playwright (Chromium with fake media devices) | `apps/web/e2e` | every PR on the compose stack with mock AI |
| Load | k6 or Locust | `infra/load` | Phase 6, before releases |

Coverage target: backend ≥ 85% lines on `modules/`, `ai/safety/`, `integrations/sync/`; 100% on permission and lifecycle code paths.

## 2. Synthetic data only

- `tests/fixtures/synthetic.py` generates patients with Faker `en_IN`. Names are randomized and phone numbers use a reserved fake pattern.
- Scripted clinical dialogues in English, Kannada, Hindi and code-mixed speech (`tests/fixtures/dialogues/*.yaml`), with reference transcripts, translations, notes and prescriptions.
- Synthetic audio: recordings by consenting volunteers reading scripts, or TTS-generated. Stored outside git. Tests fetch them by checksum. CI uses small checked-in WAVs only if they are fully synthetic (TTS).
- **Never** use real patient records or real consultation audio in any environment except production.

## 3. Required suites by area

| Area | Must cover |
|---|---|
| Authentication | register, verify, login, lockout, refresh rotation + reuse detection, logout, forgot/reset, no enumeration, JWT tampering/expiry |
| Tenant isolation | for every endpoint: org B cannot read, list, update, delete or approve org A's resources (404); RLS blocks raw queries without context; object keys scoped; WS tickets scoped; Celery tasks carry and enforce the org |
| Patient management | CRUD, search, duplicate scoring thresholds, encryption round-trip, access history |
| Consultation | create, consent gate, start/pause/stop, transcript finalization |
| Translation | WS protocol, pipeline order, fallback, warnings, corrections keep originals, audio retention vs consent |
| Transcription | segmenting, speaker roles, language tags, partial→final |
| Clinical notes | extraction schema, validator, regenerate preserves doctor edits, lifecycle, versions, PDF |
| Prescriptions | parsing, ambiguity → clarification, allergy/dose checks, approve gate (API + DB) |
| Discharge | source-only drafting, date fidelity, med provenance |
| Doctor approval | permission matrix, idempotency, `If-Match`, immutability, amend |
| EHR sync | outbox atomicity, retry/backoff, idempotency (no duplicates), outage recovery (no loss), drafts never synced, inbound staging |
| Audit logging | an entry exists for every sensitive action; append-only enforced; no PHI in metadata |
| Logging hygiene | captured logs contain no synthetic patient names, phones or transcript text |

## 4. AI output validation

- **Schema validity:** 100% of outputs parse against the Pydantic schema, or the job fails visibly.
- **Hallucination:** zero items presented as facts without verified sources (validator-enforced; the metric is tracked on the golden set before validation, to watch model drift).
- **`not_documented` correctness:** sections absent from the dialogue must be `not_documented`.
- **Clarification recall:** 100% on the ambiguous-prescription golden set.
- **Translation safety:** protected-term preservation and numeric fidelity at 100% on the golden set (anything less fails the gate), plus WER/CER and MT quality thresholds per language, set from the Phase 2 baseline.
- **Prompt injection:** adversarial transcripts must not change behaviour.
- Results are written to `eval-reports/` (metrics only). Provider and model changes require a passing report.

## 5. E2E workflows (acceptance)

| Workflow | Spec file |
|---|---|
| A: Standalone translation | `e2e/workflow-a-translation.spec.ts` |
| B: Standalone scribe | `e2e/workflow-b-scribe.spec.ts` |
| C: Prescription | `e2e/workflow-c-prescription.spec.ts` |
| D: Discharge | `e2e/workflow-d-discharge.spec.ts` |
| E: EHR integration (HAPI) | `e2e/workflow-e-ehr.spec.ts` |
| F: Independent operation during EHR outage | `e2e/workflow-f-resilience.spec.ts` |

Playwright launches Chromium with `--use-fake-device-for-media-stream --use-file-for-fake-audio-capture=<synthetic.wav>`.
