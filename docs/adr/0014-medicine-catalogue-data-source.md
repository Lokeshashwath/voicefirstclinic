# ADR-0014: Medicine catalogue data source

- **Status:** Proposed. The production source is the **product owner's decision** (licensing and cost).
- **Date:** 2026-11-28
- **Deciders:** Product owner (source and licence); engineering (loader)

## Context
Prescription drafting matches dictated names to a catalogue of generics and brands (strength, form, route,
class). The catalogue also drives allergy class matching and protects medicine names in translation. Indian
practice needs broad **brand** coverage, because doctors often dictate brands ("Dolo 650"), and the data must
be kept current as products launch and are withdrawn.

## What exists now
- Table `medicine_catalogue` (migration 0004): global rows (`organization_id` NULL) readable by every
  organization and writable by none through the app (per-command row-level security), plus
  organization-local entries (`POST /medicines`, `org:manage`).
- A **development sample** (`app/modules/medicines/data/dev_sample.json`, `source = dev_sample`): about 45
  common generics at standard strengths and 8 well-known brands. It is **not** a licensed or verified source:
  manufacturer and regulatory schedule are left empty, the API marks every row `unverified_source: true`,
  and the seeder refuses to load it when `APP_ENV=production`.

## Options for production
1. **Licensed commercial Indian drug database** (generics, brands, strengths, forms, schedules, often with
   interaction data). Best coverage and update cadence; recurring cost; the licence must allow this use.
   A drug-interaction source (Phase 4.3, `DrugKnowledgeProvider`) may come from the same vendor.
2. **Public reference lists** such as India's National List of Essential Medicines (generic names, strengths
   and forms). Free, but no brands and infrequent updates, so it is only a partial base.
3. **Organization formulary import** (CSV per hospital through the org-local entries). Exact for that
   hospital, but no shared coverage.

Recommendation: option 1 for the global catalogue, with option 3 for hospital-specific items. Option 2 is an
acceptable interim base for generics only.

## Decision criteria
Licence terms (storage, derived use, redistribution inside the product), Indian brand coverage, update
cadence and delivery format, class or ATC codes for allergy matching, cost, and whether interaction data
is included.

## Consequences
- A loader per source (`python -m app.modules.medicines.seed --<source>`), idempotent upserts keyed on
  generic + brand + strength + form, with `source` and `source_version` recorded on every row.
- Until a source is chosen, production has an empty global catalogue: every dictated name becomes a
  clarification, which is safe but slow for doctors.
