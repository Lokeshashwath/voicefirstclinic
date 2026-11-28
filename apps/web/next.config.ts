import type { NextConfig } from "next";

// The browser only ever talks to this origin. /api/* is proxied to the FastAPI backend so the
// HttpOnly refresh cookie (path /api/v1/auth) is first-party and SameSite=Strict works.
const API_INTERNAL_URL = process.env.API_INTERNAL_URL ?? "http://127.0.0.1:8010";

const isProd = process.env.NODE_ENV === "production";
// The browser connects to the API's WebSocket directly only in local development (Next does not proxy WS).
const wsOrigin = process.env.NEXT_PUBLIC_WS_ORIGIN ?? "";

/**
 * Content-Security-Policy. Next.js App Router emits small inline bootstrap scripts, so script-src needs
 * 'unsafe-inline' until nonce-based CSP (dynamic rendering + middleware) is adopted; everything else is
 * same-origin only, and the app cannot be framed. Development adds 'unsafe-eval' for fast refresh.
 */
const csp = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isProd ? "" : " 'unsafe-eval'"}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self'",
  `connect-src 'self'${wsOrigin ? ` ${wsOrigin}` : ""}${isProd ? "" : " ws: http://127.0.0.1:*"}`,
  "media-src 'self' blob:",
  "worker-src 'self' blob:",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

const securityHeaders = [
  { key: "Content-Security-Policy", value: csp },
  ...(isProd ? [{ key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains" }] : []),
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "no-referrer" },
  { key: "X-Frame-Options", value: "DENY" },
  // Microphone is needed from Phase 2 (translator / scribe) on this origin only.
  { key: "Permissions-Policy", value: "microphone=(self), camera=(), geolocation=()" },
];

const nextConfig: NextConfig = {
  output: "standalone",
  cacheComponents: true,
  partialPrefetching: true,
  poweredByHeader: false,
  experimental: {
    // Clinical screens render only after the browser-held session is restored, so pages are
    // intentionally not prerendered with data. Validate instant navigation only where opted in.
    instantInsights: { validationLevel: "manual-warning" },
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  rewrites() {
    return [{ source: "/api/:path*", destination: `${API_INTERNAL_URL}/api/:path*` }];
  },
  headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;
