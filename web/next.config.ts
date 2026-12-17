import type { NextConfig } from "next";

// Where the gateway lives. Host dev: localhost:8000. Inside compose: http://api:8000.
// Rewrites are resolved at build time, so the compose build must pass this in.
const API_ORIGIN = process.env.API_ORIGIN ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_ORIGIN}/:path*` }];
  },
};

export default nextConfig;