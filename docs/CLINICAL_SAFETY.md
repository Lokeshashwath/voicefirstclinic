# Clinical Safety

This product drafts clinical content for licensed clinicians. **The clinician is always
the decision-maker.** Every rule below is enforced in code and covered by tests. A rule
that exists only in a prompt does not count as enforced.

## 1. Safety rules → enforcement

| # | Rule | Enforcement (code) | Test |
|---|---|---|---|
| 1 | AI must not independently diagnose | Diagnoses only enter a note's `diagnosis` section with a doctor-spoken source segment, or by doctor edit. Model-inferred diagnoses go to `ai_suggestions` only. Validator downgrades unsourced diagnosis items. | `test_scribe_validator::test_unsourced_diagnosis_moved_to_suggestions` |
| 2 | AI must not finalize prescriptions | Prescriptions are created `draft`. Approve requires `rx:sign`, every item `verified` by the doctor, zero open clarifications, and a signature. Enforced by service + DB CHECK constraint. | `test_prescriptions::test_full_workflow_c_with_clarification_edit_verify_sign` (API 409 and DB `approve_gate` CHECK) |
| 3 | AI must not sign documents | Approval endpoints need an authenticated human with permission. AI jobs run as `actor_type=ai_job` and have no approval permissions. | `test_ai_job_cannot_approve` |
| 4 | No fabricated history or findings | Every item needs `source_segment_ids` / `source_record_ids` that exist and contain the cited facts (numbers checked). Unsourced items are dropped and logged. Missing → `not_documented`. | `test_scribe_validator`, `test_discharge_validator` (dates, medicines, numbers), `test_history::test_unverifiable_citations_are_dropped`, `test_rx_golden::test_llm_fabrications_are_dropped` |
| 5 | Doctors approve all clinical documents before finalization | Shared `ClinicalDocumentService` status machine. PDFs of drafts are watermarked. EHR sync only for `approved`. | `test_document_lifecycle_*`, `test_sync_rejects_draft` |
| 6 | Uncertain translations flagged | Confidence bands + warnings (`numeric_mismatch`, `unclear_term`, `protected_term_altered`, `low_asr_confidence`) shown in the UI. | `test_translation_warnings_*`, UI component tests |
| 7 | Medicine/dosage ambiguity → clarification | Ambiguity detector + clarification model. Fuzzy catalogue matches never auto-accepted. | `test_rx_parsing`, `test_prescriptions::test_ambiguity_raises_clarifications`, `ai_validation/test_rx_golden` (recall 100%, nothing filled in) |
| 8 | Original transcripts accessible | `transcripts.text` and `translations.translated_text` are immutable. Corrections stored separately. Note items link to sources. | `test_corrections_preserve_original` |
| 9 | AI suggestions distinguishable from facts | `provenance` on every item. A separate suggestions list. UI chips. PDF legend and footer. | UI + PDF snapshot tests |

## 2. Additional safeguards

- **Prescription drafted from a conversation (ADR-0020):** only the doctor's turns, and only sentences that name a
  medicine, a strength/dose or a frequency, are parsed; the patient's own medicines never become orders. The
  draft goes through the dictation rules (grounding, clarifications) and needs the doctor's approval.
- **Consent in demonstrations:** `DEMO_SKIP_CONSENT=true` skips the patient's recording consent for demos with
  synthetic patients only. Every page then shows "DEMO MODE — patient consent is not asked", and the API refuses
  to start with it in production (`core/config.py`; test `test_production_refuses_demo_consent_skip`).
- **Clean text from natural speech (ADR-0022):** an LLM may only take out fillers and stumbled repeats, and fix
  punctuation. Code keeps the line as heard unless:
  - only words were removed;
  - each removed word is a listed filler or a repeat of a word that stays;
  - numbers, medicine names and negations are unchanged;
  - no more than half the words were removed.

  `transcripts.text` is never changed. The clean line is labelled "cleaned", with the heard line one click away
  (`tidy.py`; tests `test_tidy.py`).
- **Misheard medicine names (ADR-0022):** a word close to a known medicine without being one ("Salbutal") is
  shown as a question for the doctor ("did the speaker mean Salbutamol?"). It is never replaced.
- **Translation shown before its meaning check (ADR-0022):** the code checks (numbers, medicine names) apply
  before the translation is shown. Until the back-translation check finishes, the UI says "Checking meaning…" and
  shows no confidence.
- **Allergy visibility:** allergies are pinned in the patient header of every clinical screen.
- **Drug interactions:** only from a licensed knowledge source. When unavailable, the UI says so explicitly. It never says "no interactions".
- **Dose rules:** sourced rule tables only. "No rule available" is shown as such.
- **Prompt injection:** transcripts and EHR data are delimited as untrusted data. The output schema is strict. Model output never triggers actions.
- **Mock providers:** a visible banner, `is_mock` in every response, and impossible in production.
- **Language of record:** notes are generated in the doctor's chosen documentation language. Original-language source segments stay linked.
- **Re-authentication** for approvals (org policy) and an audit trail of who approved what and when.
- **Version integrity:** every version is hashed. Approved versions are immutable. Amendments are linked.

## 3. Hazard log (living)

| ID | Hazard | Cause | Controls | Residual risk |
|---|---|---|---|---|
| H1 | Wrong dose given to patient | ASR/MT mis-hears a number | Term protection, numeric checks, `[unclear]`, doctor verify-per-item | Low with doctor review |
| H2 | Allergy missed | Allergy not recorded or not matched | Allergy pin, generic + class matching, hard warning with override reason | Medium: depends on record completeness |
| H3 | Fabricated finding in note | LLM hallucination | Source-required validator, `not_documented`, review UI linking to sources | Low |
| H4 | Mistranslated instruction to patient | MT error | Confidence + warnings, replay, doctor correction, glossary | Medium: doctor may not speak patient's language; prominent warnings |
| H5 | Wrong patient's record used | Patient selection error | Patient header with photo/MRN/DOB, confirm on consultation start, no cross-patient retrieval in Q&A | Low |
| H6 | Unsynced document assumed to be in EHR | Sync failure | Visible sync status per document, dashboard alerts | Low |

Review this log at every phase report. Before production, run a structured clinical risk
assessment with clinicians (for example, a process aligned with ISO 14971 if the device
assessment requires it).
