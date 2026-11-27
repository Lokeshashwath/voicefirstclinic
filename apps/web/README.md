# AI Clinical Copilot: web app

Next.js 16 (App Router, TypeScript strict), Tailwind CSS 4, shadcn/ui (Base UI), TanStack Query,
react-hook-form + zod, and a typed API client generated from the backend OpenAPI schema.

```bash
pnpm install
pnpm dev          # http://localhost:3010, proxies /api/* to the FastAPI backend (API_INTERNAL_URL, default 127.0.0.1:8010)
pnpm lint && pnpm typecheck && pnpm test
pnpm e2e          # Playwright end-to-end (starts the API and this app)
pnpm gen:api      # regenerate src/lib/api/schema.d.ts from ../api/openapi.json
```

Layout:
- `src/app/(auth)`: sign-in, registration, email verification, password reset, invitations
- `src/app/(app)`: authenticated shell (dashboard, patients, settings)
- `src/lib/api`: API client (in-memory access token, silent refresh with retry, problem+json errors)
- `src/lib/auth`: session context
- `src/features/*`: feature components; `src/components/ui`: shadcn/ui primitives

See the repository root `README.md`, `CLAUDE.md` and `docs/UI_GUIDE.md`.
