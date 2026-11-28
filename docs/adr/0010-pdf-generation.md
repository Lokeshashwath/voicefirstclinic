# ADR-0010: Clinical PDFs (WeasyPrint planned; fpdf2 + HarfBuzz built)

- **Status:** Accepted, **amended 2026-11-28** (see § Amendment)
- **Date:** 2026-11-27

## Context
Notes, prescriptions and discharge summaries need branded, printable PDFs with Kannada and Devanagari text, signatures and version footers.

## Decision
Render HTML/CSS (Jinja2) templates with WeasyPrint in the `pdf` worker queue. Bundle Noto Sans Kannada and Noto Sans Devanagari fonts. Draft PDFs are watermarked. Approved PDFs include the approver, registration number, version and content hash.

## Alternatives considered
- **Headless Chromium (Playwright):** excellent fidelity, but a heavy image and more memory per render.
- **ReportLab:** more code per layout, and complex-script shaping is harder.

## Consequences
- Designers can edit the templates. Complex-script shaping must be verified in tests (snapshot + text extraction).

## Amendment (2026-11-28, Phase 3): fpdf2 with HarfBuzz shaping instead of WeasyPrint
**What changed:** PDFs are drawn in code with **fpdf2** and its **uharfbuzz** text-shaping engine
(`apps/api/app/pdf/render.py`), not from HTML templates with WeasyPrint.

**Why:** WeasyPrint depends on native Pango/GTK libraries. On the Windows development machine these were the
main source of setup failures, and they enlarge the API image. fpdf2 plus uharfbuzz is pure Python wheels,
shapes complex scripts correctly (conjuncts and vowel signs in Kannada and Devanagari, joined right-to-left
Urdu and Kashmiri) and renders a note in milliseconds in the API process.

**Fonts:** Noto (SIL OFL 1.1) bundled in `app/pdf/fonts/`, registered as fallbacks so mixed-script text works:
Latin, Devanagari, Bengali, Gujarati, Gurmukhi, Kannada, Malayalam, Oriya, Tamil, Telugu, Naskh Arabic,
Meetei Mayek and Ol Chiki. This covers all 23 supported languages.

**Unchanged from the decision above:** drafts carry a "DRAFT, NOT APPROVED" watermark; approved PDFs carry
the approver, version and content hash, are stored encrypted (ADR-0012) and served from storage.

**Trade-off:** layouts are code, not designer-editable templates. Revisit (e.g. HTML templates rendered in a
separate PDF worker image) if clinics need custom letterheads beyond a logo and header text.

**Verification:** rendered test PDFs for every script were inspected visually during Phase 3. Automated tests
check that a valid PDF is produced, served for drafts and approved notes, and stored encrypted. An automated
text-extraction or snapshot check of the rendered content is still a follow-up (it needs a PDF reader
dependency in the test suite).
