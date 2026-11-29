# Regulatory assessment (SECURITY.md § 8)

**Status: prepared by engineering, not yet reviewed by qualified legal or regulatory advisers.** This document
records what the product does, and the questions each area raises, so advisers can assess it efficiently. It is
not legal advice and makes no claim of compliance. Do not describe the product as "DPDP compliant",
"ABDM certified", "HIPAA compliant" or similar until the relevant assessment or certification is complete.

| Area | Owner | Status | Outcome |
|---|---|---|---|
| DPDP Act 2023 and Rules | Owner + privacy counsel | Not started | |
| IT Act 2000 / SPDI Rules 2011 | Privacy counsel | Not started | |
| Telemedicine Practice Guidelines 2020 | Medical/legal adviser | Not started | |
| Prescription rules (NMC, Drugs and Cosmetics Rules, state e-prescription rules) | Medical/legal adviser | Not started | |
| Medical devices (CDSCO, Medical Devices Rules 2017): software as a medical device | Regulatory consultant | Not started | |
| Medical record retention | Medical/legal adviser | Not started | |
| ABDM (if pursued) | Product + ABDM sandbox | Not started | |
| Cross-border transfer (AI vendors, hosting) | Privacy counsel | Not started | |

## 1. DPDP Act 2023 and Rules
**What the product does.** Clinics and hospitals (data fiduciaries) use the platform; the company acts as their
data processor for patient data, and as a fiduciary for its own customers' staff accounts. Health data is
processed for consultations, documentation, prescriptions and EHR sync. Consent records exist for audio
capture and AI processing (per consultation). Data principal requests are supported: access (patient data
export), correction (logged and resolved with a response), erasure (two-administrator workflow with legal hold,
certificate), grievance contact per organization. Audit trail of every access. Encryption in transit and at rest.

**Questions for counsel.**
1. Role split (processor vs fiduciary) for each data category, and what the customer contract must say.
2. Whether the consent wording and capture (verbal-witnessed, tap-to-agree) meet notice and consent
   requirements; languages of the notice; withdrawal handling.
3. Children's data: verifiable parental consent requirements for paediatric patients.
4. Breach notification: current timelines, content and channels to the Data Protection Board and to data
   principals; who notifies (customer vs company).
5. Whether the company or large hospital customers could be notified as Significant Data Fiduciaries, and the
   resulting duties (DPIA, audits, DPO in India).
6. Retention: how statutory medical-record retention interacts with erasure requests (the product keeps signed
   clinical documents and the audit trail; see § 6).
7. Cross-border transfer: AI vendors' processing locations (see PROCESSORS.md) against any transfer
   restrictions notified under the Act.

## 2. IT Act 2000 and SPDI Rules 2011
Health information is sensitive personal data. The product implements encryption (AES-256-GCM fields,
envelope-encrypted objects), access control (roles, row-level security per organization), audit logging,
MFA with step-up for approvals, vulnerability scanning in CI. **Question:** whether an ISO/IEC 27001 (or
equivalent) certification is expected by customers as evidence of "reasonable security practices".

## 3. Telemedicine Practice Guidelines 2020
The product supports in-person consultations; remote use is possible if a clinic uses it during teleconsultation.
**Questions:** which obligations apply to the platform vs the practitioner (identification, consent, record
keeping); whether translated conversation records need special handling.

## 4. Prescriptions
The AI drafts prescription items only from the doctor's own dictation; the doctor verifies every item, answers
every clarification and signs with their registration number and signature image; the PDF shows generic names
where the catalogue provides them. **Questions:** validity of a digitally signed e-prescription PDF (signature
image vs Aadhaar e-sign or DSC) per state; scheduled-drug restrictions (H, H1, X) for e-prescriptions;
NMC guidance on generic prescribing and legibility.

## 5. Medical devices (SaMD)
Features to classify: drug-allergy warnings, dose checks against sourced rules (none shipped yet),
sound-alike warnings, clinical note drafting, history Q&A with citations. The AI never diagnoses, never
finalizes a prescription and never signs; interaction checks report "unavailable" without a licensed source.
**Questions:** whether any feature brings the software under the Medical Devices Rules 2017 (and which risk
class); whether disabling or re-scoping a feature (e.g. dose checks) changes that; registration path if needed.

## 6. Medical record retention
The product keeps signed clinical documents and the audit trail indefinitely by default and lets organizations
set audio and staged-import retention. **Questions:** applicable minimum retention periods (e.g. under the
Clinical Establishments rules or state law, and for inpatient records and medico-legal cases), and whether
erasure requests can ever override them.

## 7. ABDM
Not integrated yet. The FHIR R4 connector and canonical model are designed to add NRCeS profiles. Pursuing
HIP/HIU certification requires sandbox registration, profile conformance and consent-manager flows.

## 8. Other markets
HIPAA (US), GDPR (EU) and others are out of scope until a market decision is made.

## Open actions
Recorded here with owner and date once advisers are engaged.
