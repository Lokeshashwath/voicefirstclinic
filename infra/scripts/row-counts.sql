-- Row counts recorded by backup.sh and compared by restore.sh. Numbers only, never values (no PHI).
SELECT 'audit_logs', count(*) FROM audit_logs
UNION ALL SELECT 'clinical_notes', count(*) FROM clinical_notes
UNION ALL SELECT 'discharge_summaries', count(*) FROM discharge_summaries
UNION ALL SELECT 'medical_documents', count(*) FROM medical_documents
UNION ALL SELECT 'organizations', count(*) FROM organizations
UNION ALL SELECT 'patients', count(*) FROM patients
UNION ALL SELECT 'prescriptions', count(*) FROM prescriptions;
