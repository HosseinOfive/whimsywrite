# The Next server, which in production is also the only thing the browser talks
# to: Elastic Beanstalk with Compose disables its own nginx and expects the app
# to run its own proxy, and this is it. Everything else sits on internal
# networks behind the /api/* rewrite.
#
# Node 22 to match the host toolchain (v22.24.0 locally, no engines pin in
# package.json). Alpine keeps the runtime stage small; nothing here needs glibc.
FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
# `npm ci` and not `npm install`: the lockfile is the input, so a build cannot
# silently resolve a different tree than the one that was tested.
RUN --mount=type=cache,target=/root/.npm npm ci


FROM node:22-alpine AS builder
WORKDIR /app

# Measured in Phase 9 step 1: the /api/:path* rewrite destination is fixed at
# BUILD time (it lands in .next/routes-manifest.json), so it has to be an ARG --
# a runtime API_ORIGIN cannot move it. The default is the right value for every
# containerised environment, dev and production alike, because `api` is the
# compose service name in both; only host-side `npm run dev` differs, and that
# path never reaches this file.
ARG API_ORIGIN=http://api:8000
ENV API_ORIGIN=${API_ORIGIN}

ENV NEXT_TELEMETRY_DISABLED=1

COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build


FROM node:22-alpine AS runner
WORKDIR /app

ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1

# standalone's server.js binds to HOSTNAME, and Docker sets HOSTNAME to the
# container's own hostname (a hex id). Left alone the server binds to a name
# that resolves to one interface, and nothing outside the container can reach
# it. 0.0.0.0 explicitly.
ENV HOSTNAME=0.0.0.0
ENV PORT=3000

# The RUNTIME read of API_ORIGIN, the one src/lib/api/server.ts does per request
# for server components. Separate from the ARG above and genuinely overridable
# here; it is set to the same value because both talk to the same gateway.
ENV API_ORIGIN=http://api:8000

# node:alpine already ships an unprivileged `node` user (uid 1000). Reusing it
# beats inventing another: no useradd layer, and the uid is stable across the
# base image's rebuilds.
USER node

# standalone ships server.js plus a pruned node_modules -- but NOT .next/static
# or public/, which Vercel serves from a CDN. Copied in by hand, to the paths
# server.js expects, or every page renders as unstyled HTML with no JS.
COPY --from=builder --chown=node:node /app/.next/standalone ./
COPY --from=builder --chown=node:node /app/.next/static ./.next/static
COPY --from=builder --chown=node:node /app/public ./public

EXPOSE 3000

# No curl or wget in node:alpine, and adding a package for a healthcheck is a
# bigger surface than the check is worth. Node is already here.
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=5 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:3000/').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]

CMD ["node", "server.js"]
