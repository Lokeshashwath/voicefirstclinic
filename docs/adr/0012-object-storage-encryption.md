# ADR-0012: S3-compatible object storage with app-level envelope encryption

- **Status:** Accepted
- **Date:** 2026-11-27

## Context
Audio (when retained), PDFs, uploads and signatures must be encrypted at rest, tenant-scoped, and portable across storage vendors (MinIO on a VPS, or AWS S3 or another S3-compatible service later).

## Decision
- The S3 API via boto3/aioboto3, with MinIO self-hosted by default.
- The app encrypts each object with a random data key (AES-256-GCM). The data key is wrapped by the master key (`ENCRYPTION_MASTER_KEY`, KMS later). The wrapped key and key ID are stored in object metadata and the DB row.
- Keys are `org/{organization_id}/{type}/{uuid}`. Buckets are private. Downloads go through the API (authorization + audit) using short-lived signed URLs or API streaming.
- Crypto-shredding (destroying data keys) supports data deletion workflows.

## Consequences
- Storage-vendor independence, and protection even if bucket permissions are misconfigured.
- The master key must be backed up separately and safely. Losing it means losing the data.
