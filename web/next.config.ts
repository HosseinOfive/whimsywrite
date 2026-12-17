import type { NextConfig } from "next";

// Where the gateway lives. Host dev: localhost:8000. Inside compose: http://api:8000.
// Rewrites are resolved at build time, so the compose build must pass this in.
const API_ORIGIN = process.env.API_ORIGIN ?? "http://localhost:8000";

const nextConfig: NextConfig = {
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