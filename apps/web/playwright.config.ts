import { defineConfig, devices } from "@playwright/test";

import { FAKE_MIC_WAV } from "./e2e/global-setup";

/**
 * E2E against the real stack: FastAPI (dev database, Mailpit for email) + Next.js dev server.
 * Prerequisite: `docker compose -f infra/compose/docker-compose.yml --env-file .env up -d postgres redis mailpit`
 * and `uv run alembic upgrade head` in apps/api. AI providers are the development mocks.
 */
const WEB_PORT = 3010;
const API_PORT = 8010;
/** Fake FHIR R4 server (synthetic data, test tooling): Workflows E and F. */
export const FAKE_FHIR_PORT = 8095;

export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/global-setup.ts",
  fullyParallel: false,
  // One browser at a time: parallel headless Chromes starve the fake microphone of CPU, so a 1.5 s turn
  // can arrive with almost no audio ("No speech captured"). Each spec passes reliably on its own.
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["html", { open: "never" }]] : "list",
  timeout: 120_000,
  // The dev server compiles each route on first visit, which can take several seconds.
  expect: { timeout: 20_000 },
  use: {
    baseURL: `http://localhost:${WEB_PORT}`,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        permissions: ["microphone"],
        launchOptions: {
          args: [
            "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-media-stream",
            `--use-file-for-fake-audio-capture=${FAKE_MIC_WAV}`,
            "--autoplay-policy=no-user-gesture-required",
          ],
        },
      },
    },
  ],
  webServer: [
    {
      command: `uv run uvicorn app.main:app --port ${API_PORT}`,
      cwd: "../api",
      url: `http://127.0.0.1:${API_PORT}/api/v1/health/live`,
      // Never reuse a dev API: it may route to real (billed) providers via .env. Stop it before `pnpm e2e`.
      reuseExistingServer: false,
      timeout: 120_000,
      env: {
        APP_BASE_URL: `http://localhost:${WEB_PORT}`,
        ALLOWED_ORIGINS: `http://localhost:${WEB_PORT},http://127.0.0.1:${WEB_PORT}`,
        // Repeated E2E runs register many synthetic accounts from one IP.
        RATE_LIMIT_REGISTER_PER_HOUR: "1000",
        RATE_LIMIT_AUTH_STRICT_PER_MINUTE: "100",
        // Scribe jobs run in-process so the E2E stack needs no Celery worker.
        JOB_RUNNER: "inline",
        // The EHR sync worker polls the outbox in-process; fast for the browser tests.
        SYNC_POLL_INTERVAL_S: "1",
        // E2E accounts start on Enterprise so every workflow is enabled (entitlements are tested in pytest).
        SIGNUP_PLAN: "enterprise",
        // E2E always runs against the development mocks, whatever the developer's .env selects.
        AI_ASR_PROVIDER: "mock",
        AI_LANGID_PROVIDER: "mock",
        AI_MT_PROVIDER: "mock",
        AI_TTS_PROVIDER: "mock",
        AI_LLM_PROVIDER: "mock",
        AI_EXTRACTION_PROVIDER: "mock",
        SARVAM_API_KEY: "",
        ANTHROPIC_API_KEY: "",
        OPENAI_API_KEY: "",
        // The consent step is part of the flows under test, whatever the developer's .env says.
        DEMO_SKIP_CONSENT: "false",
      },
    },
    {
      command: `uv run uvicorn tests.fakes.fhir_dev_server:app --host 127.0.0.1 --port ${FAKE_FHIR_PORT}`,
      cwd: "../api",
      url: `http://127.0.0.1:${FAKE_FHIR_PORT}/fhir/metadata`,
      reuseExistingServer: true,
      timeout: 60_000,
    },
    {
      command: `pnpm dev`,
      url: `http://localhost:${WEB_PORT}/login`,
      reuseExistingServer: !process.env.CI,
      timeout: 180_000,
      env: {
        API_INTERNAL_URL: `http://127.0.0.1:${API_PORT}`,
        // The dev server does not proxy WebSockets; the browser connects to the API directly.
        NEXT_PUBLIC_WS_ORIGIN: `ws://127.0.0.1:${API_PORT}`,
      },
    },
  ],
});
