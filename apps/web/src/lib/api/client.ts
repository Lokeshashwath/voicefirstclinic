/**
 * Typed API client (generated from the backend OpenAPI schema — run `pnpm gen:api`).
 *
 * - The access token lives in memory only (never localStorage).
 * - On a 401 the client refreshes the session once (HttpOnly refresh cookie + CSRF header)
 *   and retries the original request.
 */
import createClient, { type Middleware } from "openapi-fetch";

import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type Me = Schemas["MeResponse"];
export type TokenResponse = Schemas["TokenResponse"];

export interface Problem {
  type?: string;
  title: string;
  status: number;
  code: string;
  detail: string;
  request_id?: string | null;
  errors?: { field: string; message: string }[];
  extra?: Record<string, unknown>;
}

export class ApiError extends Error {
  readonly problem: Problem;

  constructor(problem: Problem) {
    super(problem.detail || problem.title);
    this.name = "ApiError";
    this.problem = problem;
  }

  get status(): number {
    return this.problem.status;
  }

  get code(): string {
    return this.problem.code;
  }
}

let accessToken: string | null = null;
type SessionListener = (session: TokenResponse | null) => void;
const listeners = new Set<SessionListener>();

export function setSession(session: TokenResponse | null): void {
  accessToken = session?.access_token ?? null;
  listeners.forEach((listener) => listener(session));
}

export function onSessionChange(listener: SessionListener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie.split("; ").find((c) => c.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.slice(name.length + 1)) : null;
}

let refreshInFlight: Promise<TokenResponse | null> | null = null;

/** Single-flight session refresh. Resolves to null when there is no valid session. */
export function refreshSession(): Promise<TokenResponse | null> {
  refreshInFlight ??= (async () => {
    try {
      const csrf = readCookie("cc_csrf");
      if (!csrf) return null;
      const res = await fetch("/api/v1/auth/refresh", {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRF-Token": csrf },
      });
      if (!res.ok) return null;
      const session = (await res.json()) as TokenResponse;
      setSession(session);
      return session;
    } catch {
      return null;
    } finally {
      setTimeout(() => {
        refreshInFlight = null;
      }, 0);
    }
  })();
  return refreshInFlight;
}

const retryable = new WeakMap<Request, Request>();

/** Registered by the StepUpProvider: shows the code dialog, resolves true once the step-up succeeded. */
let stepUpHandler: (() => Promise<boolean>) | null = null;
export function setStepUpHandler(handler: (() => Promise<boolean>) | null): void {
  stepUpHandler = handler;
}

const authMiddleware: Middleware = {
  onRequest({ request }) {
    if (accessToken) request.headers.set("Authorization", `Bearer ${accessToken}`);
    if (!request.url.includes("/api/v1/auth/")) retryable.set(request, request.clone());
    return request;
  },
  async onResponse({ request, response }) {
    const retry = retryable.get(request);
    if (response.status === 403 && retry && stepUpHandler) {
      // Approving or signing needs a fresh second factor: ask for a code, then retry once.
      const problem = (await response.clone().json().catch(() => null)) as { code?: string } | null;
      if (problem?.code === "step_up_required" && (await stepUpHandler())) {
        retry.headers.set("Authorization", `Bearer ${accessToken ?? ""}`);
        return fetch(retry);
      }
      return response;
    }
    if (response.status !== 401 || !retry) return response;
    const session = await refreshSession();
    if (!session) {
      setSession(null);
      return response;
    }
    retry.headers.set("Authorization", `Bearer ${session.access_token}`);
    return fetch(retry);
  },
};

export const api = createClient<paths>({ baseUrl: "", credentials: "same-origin" });
api.use(authMiddleware);

function toProblem(error: unknown, response: Response): Problem {
  if (error && typeof error === "object" && "code" in error && "detail" in error) {
    return error as Problem;
  }
  return {
    title: response.statusText || "Request failed",
    status: response.status,
    code: "error",
    detail: "Something went wrong. Please try again.",
  };
}

/** Unwraps an openapi-fetch result: returns data or throws ApiError (problem+json). */
export async function unwrap<T>(
  promise: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await promise;
  if (!response.ok || error !== undefined) throw new ApiError(toProblem(error, response));
  return data as T;
}

/** Maps problem+json field errors to a {field: message} object for forms. */
export function fieldErrors(err: unknown): Record<string, string> {
  if (!(err instanceof ApiError) || !err.problem.errors) return {};
  return Object.fromEntries(err.problem.errors.map((e) => [e.field.split(".").pop() ?? e.field, e.message]));
}

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    const first = err.problem.errors?.[0];
    return first ? `${err.problem.detail}: ${first.message}` : err.problem.detail;
  }
  return "Something went wrong. Please try again.";
}

/** fetch() for non-JSON endpoints (e.g. audio) with the in-memory token and one refresh-and-retry. */
export async function authorizedFetch(url: string, init: RequestInit = {}): Promise<Response> {
  const attempt = (token: string | null) =>
    fetch(url, {
      ...init,
      credentials: "same-origin",
      headers: { ...(init.headers ?? {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    });
  const first = await attempt(accessToken);
  if (first.status !== 401) return first;
  const session = await refreshSession();
  return session ? attempt(session.access_token) : first;
}
