# ADR-0010: WeasyPrint for clinical PDFs

- **Status:** Accepted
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
