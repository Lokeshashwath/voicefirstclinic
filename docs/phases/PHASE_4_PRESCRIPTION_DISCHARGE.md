# Phase 4: Prescription & Discharge Generator (MVP Priority 3)

**Release:** `v0.4.0` · **Prerequisite:** Phase 3 · **Next:** [Phase 5: EHR Integration](PHASE_5_EHR_INTEGRATION.md)

## Goal

**Workflow C:** a doctor dictates a prescription, reviews the structured fields, resolves
clarifications, corrects and approves (signs) it.
**Workflow D:** a doctor generates a discharge summary from the inpatient record plus voice
instructions, then edits and approves it.
Also: a **patient history summarizer** with cited Q&A.

## Scope

**In:** medicine catalogue (generic/brand), dictation → structured items, ambiguity
detection + clarifications, allergy checks, dose validation, the drug-interaction interface
(licensed source), templates, doctor signature, Rx PDF; inpatient encounter details,
discharge generation (13 sections, source-linked), discharge PDF; history summary + cited Q&A.

**Out:** EHR sync (Phase 5). Any interaction-check content that isn't from a licensed source.

## Work breakdown

### 4.1 Medicine catalogue
- [ ] Migration + search (trigram on generic/brand/synonyms) + org-local entries.
- [ ] Dev seed: a **synthetic or curated sample** of common generics and brands with strengths and forms. Production data source decision → ADR-0014 (licensing, update cadence, Indian brand coverage).
- [ ] Use the catalogue in the Phase 2 term guard as well (replacing the seed list).

### 4.2 Prescription drafting
- [ ] Migrations: `prescriptions`, `prescription_items`, `prescription_templates`.
- [ ] Prompt `prompts/rx_parse/v1` + schema `PrescriptionDraft`. Rules: never fill a missing strength, frequency or duration; emit a `clarification` instead; preserve the doctor's words in `medicine_name_text`.
- [ ] Deterministic parsing helpers run **before and after** the LLM: frequency codes (OD/BD/TDS/QID/HS/SOS, "1-0-1"), durations, routes, "after food", and quantity calculation for solid forms.
- [ ] Catalogue matching: exact → synonym → fuzzy (with a threshold). A fuzzy match is **never auto-accepted**; it becomes a clarification with options ("Did you mean: A 500 mg / B 650 mg").
- [ ] **Ambiguity detector** raises a clarification for: missing strength, frequency or duration; multiple catalogue candidates; low ASR confidence on the drug or number tokens; sound-alike names (curated look-alike/sound-alike list); unit missing or implausible; conflicting instructions.
- [ ] Item status machine: `needs_clarification` → `unverified` → `verified` (doctor taps verify per item).

### 4.3 Validation
- [ ] **Allergy check:** match the medicine's generic and class against `patient_allergies` (active, not refuted). Hard warning, with an override that requires a reason (audited).
- [ ] **Dose validation:** rule table per generic (max single dose, max daily dose, by age band). Source-cited rules only. Without a rule, show "No dose rule available" (not "OK").
- [ ] **Drug interactions:** `DrugKnowledgeProvider` interface. A `none` adapter shows "Interaction check unavailable: no validated source configured". A licensed adapter is added when contracted. **No LLM-generated interaction claims.**
- [ ] Validation results stored per item with source and timestamp. Re-run on every edit.

### 4.4 Approval and signing
- [ ] Doctor signature upload (encrypted). Registration number required on the doctor profile.
- [ ] Approve gate: every item `verified`, `open_clarifications = 0`, every hard warning acknowledged, and signature present. Enforce in both the service and the DB CHECK constraint.
- [ ] On approve: active prescriptions are added to `patient_medications` (source `prescribed`), plus PDF, audit, and the `on_document_approved` hook.
- [ ] Prescription PDF: letterhead, patient (name, age/sex, MRN), date, Rx items in a table (generic name prominent, with brand if selected), instructions, follow-up, signature image, registration number, and the "AI-assisted draft verified and signed by" footer.
- [ ] Templates: save the current prescription as a template; apply a template (items arrive `unverified`).

### 4.5 Discharge summary
- [ ] Encounter admission/discharge details UI and API (inpatient type, admitted_at, admission reason/diagnosis, ward, discharged_at, discharge condition).
- [ ] Discharge voice instructions: dictation via the Phase 2 pipeline, stored as transcript segments linked to the encounter.
- [ ] Prompt `prompts/discharge_draft/v1`: inputs are **only** the encounter, observations, conditions, approved notes, approved prescriptions and dictation segments, each with IDs. Output: 13 sections, each with `sources[]` or `not_documented`.
- [ ] Validator: dates must equal the encounter fields exactly (never generated); discharge medications must map to approved prescription items or dictated segments; diagnoses must map to conditions, notes or dictation; anything else is dropped or flagged.
- [ ] Reuse `ClinicalDocumentService` (edit, regenerate section, approve, amend, versions). Streaming LLM call for long drafts.
- [ ] Discharge PDF with all 13 sections plus doctor details and signature.

### 4.6 Patient history summarizer + Q&A
- [ ] `POST /patients/{id}/history/summary`: structured summary (diagnoses, consultations, current meds, allergies, investigations, hospitalizations, timeline), with each item carrying `source_record_ids`. Validated: no source, no item.
- [ ] `POST /patients/{id}/history/ask`: retrieve this patient's records (simple ranking by type, recency and keywords; no cross-patient retrieval ever), pass them as citable documents, and return the answer + citations. If unsupported: "Not found in this patient's records."
- [ ] Citation verification: each cited quote must exist in the referenced record; otherwise drop the claim.
- [ ] UI: "History" panel in the consultation workspace + patient profile: summary cards + ask box with suggested questions; citations are clickable links to the record.

### 4.7 Frontend
- [ ] Consultation workspace **Prescription panel**: "Dictate prescription" button → items table with per-field highlights; clarification chips with options; warnings (allergy, dose, interactions unavailable); verify-per-item; Approve & Sign.
- [ ] Prescriptions list + detail + PDF; templates manager.
- [ ] Discharge Summaries list, the encounter → "Generate discharge summary" action, section editor (same component as the scribe), approve, PDF.
- [ ] Dashboard: generated prescriptions, generated discharge summaries.

### 4.8 Tests
- [ ] Unit: frequency/duration parsing, quantity calculation, ambiguity detector (table-driven: "Paracetamol twice daily" with no strength → clarification; "Dolo 650 one tab BD x 3 days after food" → full item), allergy matcher, dose rules, approve gate.
- [ ] AI validation: synthetic dictation golden set; **clarification recall** on ambiguous inputs must be 100% on the set; no filled-in missing fields.
- [ ] Discharge validator: a fabricated admission date is rejected; a discharge med with no source is dropped.
- [ ] History Q&A: answers carry citations; a question about absent data returns `not_found`; there is no cross-patient leakage (tenant + patient isolation test).
- [ ] E2E Workflow C: dictate the spec example ("Prescribe Paracetamol 650 mg, one tablet twice daily after food for three days") → structured item → edit duration → verify → sign → PDF. Ambiguous variant → clarification blocks approval.
- [ ] E2E Workflow D: inpatient encounter → dictation → generate → edit → approve → PDF.

## Exit criteria

Workflows C and D pass E2E. Approval is impossible with open clarifications (API + DB tested).
Interaction checks clearly show "unavailable" without a licensed source. History answers are cited.

## External credentials

Phase 2–3 keys; licensed drug knowledge source (optional; the feature shows "unavailable" without it).

## Kickoff prompt for Claude Code

> Read CLAUDE.md, docs/CLINICAL_SAFETY.md, ARCHITECTURE.md § 5.3, AI_PROVIDERS.md § 7 and
> docs/phases/PHASE_4_PRESCRIPTION_DISCHARGE.md. Reuse ClinicalDocumentService from Phase 3.
> Build 4.1 → 4.8 in order. Run tests after each step.
