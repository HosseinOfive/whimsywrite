import type { NextConfig } from "next";

// Where the gateway lives. Host dev: localhost:8000. Inside compose: http://api:8000.
//
// BUILD TIME, measured not assumed (Phase 9 step 1): built with
// API_ORIGIN=http://127.0.0.1:9999 and started with http://127.0.0.1:8000, a
// request to /api/genres returned 500 -- the rewrite still dialled 9999. The
// value is baked into .next/routes-manifest.json:
//   "destination": "http://127.0.0.1:9999/:path*"
// So web/Dockerfile passes it as a BUILD ARG, not a runtime variable.
//
// Contrast src/lib/api/server.ts, whose own API_ORIGIN is read at RUNTIME: the
// same build served /dashboard correctly against :8000. Two reads of one
// variable name, with two different lifetimes; the Dockerfile sets both.
const API_ORIGIN = process.env.API_ORIGIN ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  // Ship a self-contained server.js plus only the node_modules actually
  // reached, so the runtime image needs no npm install and no package.json.
  // Caveat the Dockerfile has to handle: standalone deliberately EXCLUDES
  // .next/static and public/, because they are normally served by a CDN.
  output: "standalone",

  // Tailwind v4's native Turbopack loader (no PostCSS step). Every CSS file
  // goes through it, which is what turns @import "tailwindcss" / @theme into CSS.
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
      },
    },
  },

  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_ORIGIN}/:path*` }];
  },
};

export default nextConfig;