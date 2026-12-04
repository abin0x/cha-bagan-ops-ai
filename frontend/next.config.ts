import type { NextConfig } from "next";

/**
 * Ingress note. In the full topology HAProxy is the single browser origin:
 * pages and /_next/* go to this Next.js server, /api and /api/* go to a
 * Django API replica. When the console runs without HAProxy (local development,
 * the Playwright fixture profile), CHABAGAN_DEV_INGRESS=1 maps the same
 * /api prefix to CHABAGAN_API_ORIGIN once, here. Rewrites are resolved at
 * build time, so set both variables before `next build`.
 *
 * CHABAGAN_API_MODE=django runs the Incidents section on the Django session API: point both
 * CHABAGAN_API_ORIGIN and CHABAGAN_BACKEND_ORIGIN at the backend. NEXT_DIST_DIR lets a second
 * build with other rewrites sit next to the default one (the Playwright Django profile uses it).
 */
const devIngress = process.env.CHABAGAN_DEV_INGRESS !== "0";
const apiOrigin = process.env.CHABAGAN_API_ORIGIN ?? "http://127.0.0.1:8000";
const operatorOrigin = process.env.CHABAGAN_BACKEND_ORIGIN ?? "http://127.0.0.1:8080";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  distDir: process.env.NEXT_DIST_DIR || ".next",
  poweredByHeader: false,
  devIndicators: false,
  output: "standalone",
  async rewrites() {
    if (!devIngress) return [];
    return [
      { source: "/operator/:path*", destination: `${operatorOrigin}/operator/:path*` },
      { source: "/api", destination: `${apiOrigin}/` },
      { source: "/api/:path*", destination: `${apiOrigin}/:path*` },
    ];
  },
  async headers() {
    return [
      {
        source: "/:path((?!_next/static).*)",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "same-origin" },
          { key: "X-Frame-Options", value: "DENY" },
        ],
      },
    ];
  },
};

export default nextConfig;
