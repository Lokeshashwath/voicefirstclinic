# Partner API guide

For EHR, laboratory and hospital-system partners that integrate with an organization using AI Clinical Copilot.
API access is a plan feature (`api_access`). The organization's administrator creates the client; the platform
never issues credentials to a partner directly.

## 1. Get credentials

The administrator opens **Settings → API access → New client**, chooses the scopes and a rate limit, and gives
you the `client_id` and `client_secret` through a secure channel. The secret is shown once. Ask for it to be
rotated if it is lost or exposed; revoking a client stops it immediately.

| Scope | Allows |
|---|---|
| `patient:read` | Search and read patients and their records (allergies, conditions, medications, timeline) |
| `patient:write` | Register patients (the duplicate check applies) |
| `document:read` | Read approved documents and download their PDFs |

Drafts are never available: clinical documents are visible to partners only after a doctor approves them.

## 2. Get an access token (OAuth 2.0 client credentials, RFC 6749 § 4.4)

```http
POST /api/v1/oauth/token
Authorization: Basic base64(client_id:client_secret)
Content-Type: application/x-www-form-urlencoded

grant_type=client_credentials&scope=patient:read
```

Response:

```json
{"access_token": "eyJ...", "token_type": "bearer", "expires_in": 900, "scope": "patient:read"}
```

The credentials can also be sent as `client_id` and `client_secret` form fields. Omit `scope` to receive all of
the client's scopes. Tokens last 15 minutes: request a new one when it expires (there is no refresh token).

## 3. Call the API

Send `Authorization: Bearer <access_token>` with every request. The endpoints and schemas are the same as for
the web application (OpenAPI at `/api/v1/openapi.json`); a request outside the token's scopes returns `403`.
All data is limited to the organization that created the client.

## 4. Limits and errors

- Each client has a per-minute request limit set by the administrator. Over the limit: `429` with
  `Retry-After: 60`.
- Errors use RFC 9457 problem details (`application/problem+json`): `type`, `title`, `status`, `code`, `detail`.
- `401`: missing, expired or invalid token, or the client was revoked. `403`: outside the scopes, or the
  organization's plan does not include the feature.

## 5. Your obligations

- Treat every response as health data: encrypt it in transit and at rest, keep it no longer than needed, and
  follow your data processing agreement with the organization.
- Never log patient names, contact details or clinical content; log request ids (`X-Request-ID`).
- Every call is recorded in the organization's audit log with your client's identity.

## 6. Receiving documents instead of polling

If your system can receive pushes, ask the administrator to configure an EHR connection instead (FHIR R4, REST,
signed webhooks or HL7 v2): approved documents are then delivered to you with retries and idempotency keys.
See INTEGRATION_GUIDE.md.
