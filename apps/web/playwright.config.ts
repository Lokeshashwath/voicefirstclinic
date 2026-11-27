import { defineConfig, devices } from "@playwright/test";

/**
 * E2E against the real stack: FastAPI (dev database, Mailpit for email) + Next.js dev server.
 * Prerequisite: `docker compose -f infra/compose/docker-compose.yml --env-file .env up -d postgres redis mailpit`
 * and `uv run alembic upgrade head` in apps/api. AI providers are the development mocks.
 */
const WEB_PORT = 3010;
const API_PORT = 8010;

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["html", { open: "never" }]] : "list",
  timeout: 60_000,
  use: {
    baseURL: `http://localhost:${WEB_PORT}`,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `uv run uvicorn app.main:app --port ${API_PORT}`,
      cwd: "../api",
      url: `http://localhost:${API_PORT}/api/v1/health/live`,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
      env: { APP_BASE_URL: `http://localhost:${WEB_PORT}` },
    },
    {
      command: `pnpm dev`,
      url: `http://localhost:${WEB_PORT}/login`,
      reuseExistingServer: !process.env.CI,
      timeout: 180_000,
      env: { API_INTERNAL_URL: `http://localhost:${API_PORT}` },
    },
  ],
});
