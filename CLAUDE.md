# WhimsyWrite 2.0 (sf2_prototype): guide for Claude Code

A distributed multi-agent AI storytelling app, built as a portfolio project. Its purpose is to demonstrate senior-level engineering judgment, so **every change should be explainable**. When you make a decision, say why, including when something is a trade-off or deliberately over-engineered.

## Branches: `main` is the reference implementation, `deploy/aws-ec2` is production

Since Phase 9 step 3 the repository has two long-lived branches, and the split is
deliberate rather than a workflow habit.

- **`main` is finished, and a GitHub ruleset holds it that way.** It is the
  reference implementation — the thing a reader is pointed at to see the
  architecture — and it does not change for deployment reasons. The ruleset is
  belt to the trust policy's braces: the policy makes a push to `main`
  *powerless*, the ruleset makes it *not happen*, and the second is what stops a
  deploy commit landing there by habit at 2am.
- **`deploy/aws-ec2` holds production configuration**: the single-host compose
  override, the Caddy image, `infra/aws/`, and the GitHub Actions workflow. Every
  commit from step 3 onward goes here.
- **Changes flow one way: `main` → `deploy/aws-ec2`.** If `main` ever changes,
  merge it in. Never merge or rebase the deploy branch back into `main`, and
  never commit to `main` from a deploy step.

Why split at all, rather than put the deployment on `main`? Two reasons, and the
second is the one that matters. First, a reader of `main` sees the system, not
the plumbing of one particular host. Second, **production triggers on branch
identity**: the workflow runs only on `deploy/aws-ec2`, and the AWS OIDC trust
policy will only issue credentials for

```
repo:HosseinOfive@187822889/whimsywrite@1249674816:ref:refs/heads/deploy/aws-ec2
```

— `StringEquals`, not `StringLike`, no wildcard, and explicitly not `main`. A
push to `main` cannot build an image, cannot reach ECR, and cannot deploy, even
by `workflow_dispatch`. That is a security property, and it only exists because
the branch is the boundary.

Hossein pushes `deploy/aws-ec2` himself.

### The subject claim is ID-qualified, and CloudTrail is how you find out

The first real workflow run failed at the credential exchange with
`Not authorized to perform sts:AssumeRoleWithWebIdentity`, while `verify` and
`e2e` passed. The error names no claim and no value, so there is nothing in the
GitHub logs to debug: the token is minted by GitHub, rejected by AWS, and the
only party that saw both is AWS.

**CloudTrail logs the `sub` GitHub actually presented.** Failed
`AssumeRoleWithWebIdentity` calls appear in the management event history even
though no credentials were issued, and the request parameters carry the
subject. That is the whole diagnosis:

```fish
aws cloudtrail lookup-events \
  --lookup-attributes AttributeKey=EventName,AttributeValue=AssumeRoleWithWebIdentity \
  --start-time (date -u -d '2 hours ago' +%Y-%m-%dT%H:%M:%SZ) \
  --region us-east-1 \
  --query 'Events[].CloudTrailEvent' --output text \
  | jq -r 'fromjson? // empty
           | {when: .eventTime, error: .errorMessage,
              type: .userIdentity.type, sub: .userIdentity.userName,
              role: .requestParameters.roleArn}'
```

For a web-identity call CloudTrail records `userIdentity.type:
"WebIdentityUser"` and puts **the subject claim in `userIdentity.userName`**.
Print the whole `userIdentity` if a field has moved; the point is that the event
is recorded even though no credentials were issued, and it names the claim.

It showed:

```
repo:HosseinOfive@187822889/whimsywrite@1249674816:ref:refs/heads/deploy/aws-ec2
```

not the `repo:<owner>/<repo>:ref:...` the policy required. **GitHub qualifies
both halves with their numeric database ids**, and the ID-qualified form is
strictly better to pin: a login or a repository name can be renamed, and the old
name can then be registered by somebody else — who would inherit a trust policy
that still names it. An id is permanent and cannot be re-registered. So this was
not a workaround; it is the identifier the policy should have matched from the
start.

Consequences, all of which later steps must respect:

- **`infra/aws/github-subject.sh` is the single derivation.** `gh_identity`
  reads owner and repo from the git remote and both ids from
  `gh api repos/<owner>/<repo>`; `gh_subject <suffix>` builds
  `repo:<owner>@<id>/<repo>@<id>:<suffix>`. Step 3's push role passes
  `ref:refs/heads/deploy/aws-ec2`; **step 4's deploy role passes
  `environment:production`**. One function, because two scripts deriving the
  prefix separately would drift the first time one was edited — producing a role
  that trusts nothing, which fails closed but costs another CloudTrail query.
- **There is no fallback to the name-only form.** If `gh` is missing,
  unauthenticated, or the API call fails, the script refuses. A fallback would
  emit a subject that cannot match, and the symptom would be the same opaque
  "Not authorized", a day later, in CI.
- **`check_trust_policy.py` has two modes.** On the committed *template* (what CI
  checks) the ids may be the two placeholder tokens and only the shape is
  asserted. On the *rendered* document (what `github-oidc.sh` checks moments
  before AWS receives it) the ids must be digits, and `--expect-sub` asserts the
  whole subject equals the one just derived from the live API. The distinction
  matters: **shape alone cannot catch an id that is well-formed and wrong** —
  `@9999999999` passes every shape rule — so only the apply-time check with
  `--expect-sub` catches that, and only because it has the API to compare
  against.
- In `render()`, **the `_ID_` substitutions must come first**: `__GITHUB_OWNER__`
  is a prefix of `__GITHUB_OWNER_ID__`, so the short one first turns
  `__GITHUB_OWNER_ID__` into `HosseinOfive_ID__` — wrong in a way only
  CloudTrail could explain.

## Working agreement

- **Explain the architectural "why"** for each change, not syntax. Hossein reviews and learns from every diff.
- **One build step = one or more focused commits**, each at a clean checkpoint, with messages in the style of the existing history (imperative, specific).
- **Before editing a file you haven't read in this session, read it.** Give edits, not wholesale replacements of generated or existing files. (A full replacement of `next.config.ts` once deleted the Tailwind loader.)
- **Verify before declaring done:** `npx tsc --noEmit`, `npm run lint`, and the step's checks below. Report what you ran and what it showed.
- **Pause for Hossein's review** at the end of steps 5 and 6. They carry the subtle correctness risks and are interview material.
- Don't invent backend facts. If a route, field or node name isn't in this file, read the code.

## Run it

```fish
# backend (everything containerized, web included)
docker compose up -d                      # wait for "Uvicorn running" in: docker compose logs --tail 5 api
docker compose up -d --build api          # after gateway code changes

# APP_ENV is REQUIRED. Every Python service declares ${APP_ENV:?...}, so compose
# refuses to start without it; .env sets APP_ENV=development.
# db and redis sit behind the `localdata` profile (COMPOSE_PROFILES=localdata in
# .env) and caddy behind `tls`. Since step 3 production runs db and redis as
# containers too -- prod.yml resets both profiles -- so the profile is now about
# keeping dev's `down` honest, not about RDS.
COMPOSE_PROFILES=localdata docker compose down   # plain `down` leaves db+redis UP

# the schema. `up` already runs it; this is the on-demand, idempotent form.
docker compose run --rm migrate

# the TLS edge, as production serves it (needs SITE_DOMAIN; localhost gets
# Caddy's internal CA, and deliberately no HSTS)
COMPOSE_PROFILES=localdata,tls SITE_DOMAIN=localhost docker compose up -d

# frontend (host, for HMR). The CONTAINER serves 3002; 3001 stays free for this.
cd web; npm run dev -- -p 3001            # http://localhost:3001
npm run api:types                         # regenerate src/lib/api/schema.d.ts from the gateway's OpenAPI
npm run build; and npm run start -- -p 3001   # production check (gzip active: SSE must still stream)

# production shape, rendered and asserted (no AWS involved)
./scripts/render_deploy_compose.sh        # -> deploy/ (gitignored), then checks it
python3 -I scripts/check_deploy_compose.py deploy/docker-compose.yml
./scripts/check_fake_guards.sh            # every fail-closed guard, 61 cases

# e2e against the CONTAINERIZED web instead of the suite's own next start
E2E_BASE_URL=http://127.0.0.1:3002 npm run e2e

# reset a day's spend counter in dev (keys are per UTC day, so use date -u)
set RPW (docker compose exec -T api printenv REDIS_URL | string replace -r '.*://:([^@]*)@.*' '$1')
docker compose exec -T redis redis-cli -a $RPW --no-auth-warning KEYS 'sf2:cap:*'
docker compose exec -T redis redis-cli -a $RPW --no-auth-warning DEL "sf2:cap:daily_turns:"(date -u +%F)
```

**`npm run e2e` trusts whatever is in `.next`.** It runs `next start`, which serves
the last build — so after any probe build (say `API_ORIGIN=... npm run build` to
check where a rewrite points), **rebuild before running the suite** or it tests
the probe. A stale build is invisible to it: the failure looks like a broken app.

Shell is **fish**. Gotcha: an empty variable inside a word deletes the whole word (`localhost:8000/games/$GID` disappears if `$GID` is empty), so guard against that.

Dev users (password `p7testpw`): `p7-free@example.com`, `p7-premium@example.com`, `p7-admin@example.com`.

Ports: api 8000 · **web container 3002** (`WEB_HOST_PORT`) · **HMR `next dev` 3001** · **e2e 3100** · Prometheus 9090 · Grafana 3000 · Postgres 5432. Three web ports because they are three different servers: `docker compose up -d` now runs a containerized `web`, and it deliberately avoids 3001 so host-side HMR keeps the port it has always had.

## Architecture (decided; don't relitigate without asking)

```
browser ──► Next.js 16 (web, :3001)
              ├─ pages (server components fetch the gateway directly, forwarding the cookie)
              └─ /api/*  ──rewrite──►  FastAPI gateway (api, :8000)
                                         ├─ auth: JWT in an httpOnly cookie (Bearer header still accepted)
                                         ├─ LangGraph → A2A agents → MCP tool servers → OpenAI / Pinecone / Postgres
                                         └─ Redis turn locks; Prometheus metrics
```

- **The browser only talks to Next.** `web/next.config.ts` rewrites `/api/:path*` to `${API_ORIGIN}/:path*`, so everything is same-origin with no CORS. The gateway keeps clean paths (`/auth/login`, not `/api/auth/login`).
- **Auth:** `/auth/login` sets the `sf2_token` cookie (`HttpOnly; SameSite=Lax; Secure` when `COOKIE_SECURE=true`) and still returns the token in the body for curl and tests. `/auth/logout` clears it. `get_current_user` reads the Bearer header first, then the cookie. Missing or invalid credentials give **401** (not 403). The JWT carries `sub` and `tier`; Phase 7 cost metrics depend on `tier`.
- **The gateway is the only place auth is enforced.** `web/src/proxy.ts` (Next 16's rename of middleware; use `proxy.ts`, **not** `middleware.ts`) only redirects visitors with no cookie on `/dashboard`, `/new`, `/play`, `/admin`. It never decodes the JWT. `/login` and `/register` never redirect logged-in users away, because with an expired cookie that would loop.
- **SSE is proven through the rewrite in dev and in `next start`.** Every streaming response must send `gateway/services/sse.py`'s `SSE_HEADERS` (`Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`). `no-transform` is what makes Next's gzip skip the stream. Don't set `compress: false`.
- **Tailwind v4 goes through its Turbopack loader**, registered in `next.config.ts` under `turbopack.rules["*.css"]`. There is no `postcss.config`. Keep that block when editing the config.

## Frontend conventions

- **Design source of truth: `web/DESIGN.md`.** Read it before any UI work. Tokens live in `web/src/app/globals.css`, and Tailwind's default colours, radii, shadows, text sizes and easings are **deleted**, so `rounded-2xl`, `shadow-lg` and `bg-indigo-600` generate nothing. Use only token utilities: `bg-paper`, `bg-paper-2`, `text-ink`, `text-ink-soft`, `text-ink-faint`, `border-rule`, `bg-rubric`/`text-rubric`, `font-serif`/`font-sans`, `text-title|story|body|margin|meta`, `rounded-pill` (audio toggle only), `ease-out`, `ease-in-out`.
- **One rubric (accent) element per screen state.** Genre ink comes from `data-genre="fantasy|horror|cyberpunk"` on the story page root; it switches `--rubric` and nothing else.
- **Components that already exist; use them, don't re-create them:**
  - `components/ui/Button` (primary ink / secondary hairline, `pending` state)
  - `components/ui/Field` (label + input + error, password show/hide)
  - `components/ui/FormNote` (form-level message with a rubric rule)
  - `components/motion/MagneticCTA`: **landing page only** (the label moves, not the button)
  - `components/motion/TiltCard`: **dashboard volumes only** (velocity lean, max 3°)
  - `components/motion/SquashToggle`: **audio narration only** (native `role="switch"`)
  - `components/motion/ProgressRule`: story progress (scaleX, linear, animates only on change)
  - `components/motion/StreamingText`: paced reveal at 60 chars/s, decoupled from network chunks, sentence-level `aria-live`. **Contract: one instance per turn, `key={turn_id}`;** history and resyncs render with `streaming={false}`. Text already shown must never animate again.
  - `.press` / `.press-soft` classes (the `scale` property; composes with Motion transforms), `.rubric`, `.dropcap`, `.marginalia`
  - `lib/motion.ts`: `useRichMotion()` (fine pointer AND no reduced motion), spring constants
- **API access:**
  - Browser code: `api<T>(path, { method, json })` from `lib/api/client.ts` (goes through `/api`; the cookie travels automatically).
  - Server components: `serverApi<T>(path, returnTo)` from `lib/api/server.ts` (calls `API_ORIGIN` directly, forwards the cookie, and **redirects to `/login?next=` on 401**). It's marked `server-only`.
  - Errors: `ApiError { status, detail }`. `detail` is a string for most errors, a list for 422 (use `fieldErrorsFrom422`), and an object for turn 409s (`{ error, turn_count }`).
  - Types: `lib/api/types.ts` gives names to `schema.d.ts`. After any backend response change, run `npm run api:types`. **Every endpoint the UI calls should have a `response_model`**, so its type is generated rather than hand-written. (`/genres`, `/auth/me` and `/auth/login` don't have one yet; add models when you first use them.)
  - Redirect targets from `?next=` always go through `safeNext()` (open-redirect guard).
- **Forms:** client-side `fetch`, not Server Actions, so the gateway's `Set-Cookie` reaches the browser directly. `noValidate`; the client checks only emptiness; the server owns the rules. Keep `pending` true through a successful navigation.
- **Markup:** never put block content (`div`, `p`, components that render them) inside `<p>`; it breaks hydration. `layout.tsx` has `suppressHydrationWarning` on `<html>` because browser extensions inject attributes there; it covers only that element.
- **Voice (DESIGN.md §10):** say what happened, then what to do. No "Oops", no "Something went wrong", no exclamation marks, no marketing verbs.

## Backend facts the UI depends on

- `POST /games/new {genre_id, title}` returns `{game_id, title, genre, progress, status}`. It checks the genre's tier (403 "The X genre requires the Y tier.") **before** the per-tier active-game limit (403; free 1, premium 5, admin effectively unlimited).
- `GET /games?status=active|ended` returns `GameSummary[]`, newest first.
- `GET /games/{id}` returns `GameDetail`: `turns` (oldest first: `turn_id`, `turn_number`, `user_choice` (null on the opening turn), `story_segment`), `choices` (`[]` when ended or before the opening turn), `turn_count`, `progress`, `status`, `ending_type`, `ending_summary`. All reads happen in one REPEATABLE READ transaction. Another user's game gives 404, not 403.
- `GET /genres` returns `[{id, name, description, tier_required, locked}]`, playable genres first. Locked genres are shown, not hidden.
- `POST /games/{id}/turn {turn_number, choice}`:
  - **New turn:** `turn_number = turn_count + 1`.
  - **Opening turn:** `turn_number: 1, choice: ""`.
  - **Retry of the latest turn with the same choice:** replayed from Postgres at no cost.
  - **Stale:** 409 with `detail = {error, turn_count}`. Resync from `turn_count`.
  - **Duplicate in flight** (Redis lock): 409 with the same shape.
  - **Ended game:** 400.
  - **Agent failure:** 502.
  - Response: `{turn_id, story_segment, choices, progress, should_end, ending_type, ending_summary}`.
- `ending_type`: `progress_100` | `turn_limit`. Narration audio is premium-only. **Read `gateway/routers/narration.py` for its route and response before building the player.**
- Gateway gotchas: asyncpg returns JSONB as a **string** (`json.loads` it); the OpenAI client is `AsyncOpenAI` with `await client.chat.completions.create(...)`, and `message.content` is a JSON string. Never hold a DB connection during a slow call. Multi-table writes go in one transaction.

## Build plan

**Steps 0–8 are done.** 0–3: backend contracts, the SSE spike, the design system and motion primitives, the data layer, auth pages. 4–9 are recorded below, each with what it settled — the detail is kept because the reasoning is interview material, not because anything is outstanding. **Phase 8 is complete.** A whiteboard with the plan exists in the claude.ai project.

### Step 4: Dashboard and new game — **done**
- `/dashboard` (server component via `serverApi`): Active and Completed sections. Each game is a "volume" in a `TiltCard` (`bg-paper-2`, square corners: genre in `.rubric`, title in serif, `turn n · p%` in tabular `text-meta`). The empty state is a sentence plus a link to `/new`. A header has the wordmark and a sign-out button (`POST /auth/logout`, then `router.replace("/")` and `router.refresh()`).
- `/new`: genres from `GET /genres`. Locked genres are visible, inert, and say why ("Horror is a premium genre."). There's a title field. Submit calls `POST /games/new` and then navigates to `/play/{game_id}`. Show both 403 messages through `FormNote`.
- Optional: a view-transition morph from a volume to the story title. Check the installed Next version's docs for whether `experimental.viewTransition` is needed; skip it if it's flaky.
- **Done when:** a new user can register, create a game in an unlocked genre, see it on the dashboard, and gets the right message for a locked genre or the game limit.

### Step 5: Story page — **done** (reviewed)
- `/play/[id]`: the server loads `GameDetail` with `serverApi`, then hands it to a client `PlayClient`. Set `data-genre` on the root.
- Transcript: each past turn shows the player's choice (serif italic, `ink-soft`) and then the segment (`StreamingText streaming={false}`, keyed by `turn_id`). The opening turn uses `.dropcap`; later turns begin with a `¶` pilcrow.
- `turn_count == 0` and not ended: auto-submit the opening turn (`turn_number: 1, choice: ""`) exactly once. Guard against React StrictMode's double effect, which would otherwise send two requests.
- Choices: the rows from DESIGN.md §8. Keys `1`/`2`/`3` select and Enter commits. The committed row turns `bg-rubric text-paper` with a `■` marker; the others go inert.
- **409 handling:** refetch `GET /games/{id}` through `api`, replace the state, and show a `FormNote` ("This turn was already played elsewhere. Picking up where the story is now."). For the lock-busy 409, poll the snapshot every few seconds until `turn_count` increases, with a note. Decide the exact UX with Hossein.
- `ProgressRule` at the top. When `should_end`: the ending ceremony (DESIGN.md §9: final segment, then a rubric rule drawn across the page with `clip-path`, then the `ending_summary`) and a link back to the dashboard.
- Premium: a `SquashToggle` labelled "Narration" plus the audio player (read the narration route first). Free users don't get a disabled toggle; they see nothing, or one line explaining it's a premium feature.
- **Done when:** a full story can be played from a fresh game to an ending, a reload mid-story rebuilds exactly, two tabs produce a clean resync, and the whole thing works keyboard-only.

### Step 6: Real streaming — **done** (reviewed)
Built to these constraints, all of which held:
- **The turn must be a POST.** Don't add a GET that starts a turn: with `SameSite=Lax`, a cross-site link could trigger a cookie-authenticated GET, which would spend money. So the client uses `fetch` with a `ReadableStream` and parses the SSE frames itself (or uses a small fetch-based SSE parser), **not `EventSource`**, which can only send GET. Verify that a POST stream also passes through the rewrite and `next start` unbuffered, the same way the GET probe did.
- **Reuse, don't fork, the turn logic.** Extract the shared checks from `submit_turn` (ownership, `turn_number` rules, replay, ended guard) so the JSON and streaming endpoints behave identically. A replay emits a single completed event.
- **Event schema (suggested):** `stage {node, phase: "start"|"end"}`, `segment {turn_id, story_segment, choices, progress, should_end, ending_type, ending_summary}`, `error {status, detail}`, `done`. Read `gateway/orchestrator/graph.py` for the real node names. Stage start events need `astream_events` or a custom stream writer, because `stream_mode="updates"` only reports node completions.
- **Honest limit:** story text is generated inside an MCP tool behind an A2A agent, so it arrives **whole** when the narrative node finishes, not token by token. The 60 chars/s paced reveal is what makes it read as a stream. True token streaming would need A2A `message/stream` plus MCP progress. It's a possible extension; document it, and don't fake it.
- **Client disconnects:** prefer running the graph as a background task feeding a queue, so a closed tab doesn't cancel a half-finished, already-paid-for turn; the reload then shows the committed turn. Keep the Redis lock semantics and Phase 7 metrics (`TURN_OUTCOMES` and the rest) exactly as before.
- Marginalia: map `stage` events to the copy in DESIGN.md §8 ("consulting the lore…", "the characters stir…", "weighing an ending…"). **Show a note only when its event actually arrived.** Notes settle to `ink-faint` when the turn completes.
- **Done when:** stage notes appear live during a real turn, the text reveals smoothly, a production build streams unbuffered, and closing the tab mid-turn followed by a reload shows the committed turn.

### Step 7: Admin — **done**
- `/admin` (admin tier; the gateway enforces it, and the UI just hides the link from others): a lore upload form (find the existing upload route in the gateway/knowledge-tools code) and an embedded Grafana dashboard.
- **Grafana must not be exposed directly.** Add a gateway route such as `/admin/grafana/{path}` behind `require_tier("admin")` that proxies to `http://grafana:3000` (`httpx`, streamed). Configure Grafana for a sub-path (`GF_SERVER_ROOT_URL`, `GF_SERVER_SERVE_FROM_SUB_PATH=true`), embedding (`GF_SECURITY_ALLOW_EMBEDDING=true`), and anonymous Viewer access, which is safe only because Grafana is reachable solely through the admin-gated proxy (Phase 9 removes its published port). The iframe points at `/api/admin/grafana/d/sf2-overview?kiosk`. Verify each Grafana setting against the docs for the running version (13.4).
- **Done when:** the admin user sees live panels, and free and premium users get 403 on the proxy route even with a hand-crafted URL.

### Step 8: Audit pass — **done**
Nineteen findings, listed with file and line before anything was touched, then fixed in eight themed commits. What it changed that later work must respect:

- **The palette in `globals.css` is correct and DESIGN.md was stale**, not the other way round. Aged rag paper (`#EBDFC4`) is deliberate. DESIGN.md §3/§4 now carry the measured contrast numbers.
- **`--measure-story: 768px`** is the §5 66ch measure resolved once. Use it, not `max-w-[66ch]`, anywhere a sans container wraps serif story text: `ch` is measured in the element's own font, so the class silently means two different widths.
- **`.rubric` is uppercase at 0.8em**, because Literata through `next/font` ships no `smcp` and synthesised small caps look thin.
- **`.tap`** lifts a small text control to the 44px touch minimum invisibly (padding plus matching negative margin). Horizontal padding is capped at 12px so header links with `gap-6` never overlap.
- **Durations come from tokens** via Tailwind 4.3's `duration-(--dur-quick)`; `--default-transition-timing-function` is `ease`, since Tailwind's own default opens with an ease-in §9 bans.
- **Focus survives a turn.** Committing disables the rows, which drops focus to `<body>`; `Choices` puts a keyboard reader back on the first new choice, and `PlayClient` hands them the ending section when the story ends. The test is `:focus-visible` at commit time, so a mouse reader is never moved.

Reduced motion, 200% zoom and 375px all passed unchanged. Chrome's extension dropped out before the last two commits could be confirmed visually — worth one look at `/admin` and at a keyboard-played ending.

### Step 9: Prove it — **done**
Playwright end-to-end, in **two tiers** (agreed with Hossein).

**Default run — `FAKE_LLM=1`, faked at the lowest layer only.** The MCP tool servers are what pretend: `story-tools` returns canned schema-valid JSON (a segment, three choices, a fixed large `progress_delta`), `knowledge-tools` returns no lore, `audio-tools` returns a tiny static file. *Everything above stays real* — A2A, LangGraph, Redis locks, Postgres, SSE, cookies, metrics, the UI. A story reaches `progress_100` in about four turns. Deterministic, free, fast. (Free only since Phase 9 step 1: see the correction below about the narrative-director lore planner, which sits above the faked layer.)

**One `@live` smoke test.** Real OpenAI, a test-only turn limit of 2 from an env var, exercising the `turn_limit` ending. Excluded from the default run.

**Guards, non-negotiable:**
- Every service **refuses to start** if `FAKE_LLM` or the turn-limit override is set while `APP_ENV=production`.
- Faked calls are counted in metrics under their own label, so they can never be read as real spend.

**Coverage:** register → new game → play to an ending (choices driven by keyboard only) → the dashboard shows it completed; the locked-genre message; a two-tab 409 resync; a reload mid-story rebuilding exactly.

**Built, and what later work must respect:**

```fish
npm run e2e        # 10 tests, ~22s, free. Needs: docker compose -f docker-compose.yml -f docker-compose.e2e.yml up -d
npm run e2e:live   # 1 test, ~27s, REAL SPEND (~$0.014/run). Needs the plain stack plus MAX_TURNS_FREE=2
```

- **The suite runs the production build on :3100**, not `next dev` — `next start` gzips, and `no-transform` is the only reason SSE survives it. Port 3100 so a dev server on 3001 is never disturbed. `live` is a separate Playwright *project*, not a grep flag, so it cannot start by forgetting something.
- **Everything is located by role and label, never a test id.** Three of the four test bugs found were only visible because of that. Two helpers exist because of what they taught:
  - `formNote(page)` excludes `#__next-route-announcer__`, the empty `role="alert"` Next renders on every page, which otherwise trips strict mode.
  - `pickGenre(page, …)` clicks the wrapping `<label>`: `GenrePicker`'s radio is `.sr-only`, so `.check()` waits forever. Never "fix" that with `force: true` — it would pass while proving nothing.
- **`settledTranscript(page)`, never a raw `allInnerTexts()`, when comparing transcripts.** `StreamingText` reveals at 60 chars/s, so a tab that just played a turn is mid-animation while a resynced or reloaded tab shows it whole. It waits for stability, not a fixed sleep, so it survives the pace being retuned.
- **Test users must be `@example.com`.** Pydantic's `EmailStr` refuses `.test` as a reserved special-use name.
- **The fake sits behind three independent layers:** `FAKE_LLM` is declared only in `docker-compose.e2e.yml`; that file pins `APP_ENV=test`; and the import-time guard catches every other route. `APP_ENV` and `MAX_TURNS_FREE` are declared in the base compose — without that the guards read correctly and protected nothing.
- **The guards fail CLOSED and must stay that way.** `FAKE_LLM` and `MAX_TURNS_FREE` are honoured only when `APP_ENV` is explicitly `development` or `test`; missing, empty, misspelled or unknown all count as production and refuse to start. Never reintroduce `os.getenv("APP_ENV", "development")` — a permissive default re-opens the allowlist, and a host that forgets the variable (Elastic Beanstalk, ECS, k8s) is exactly the one at risk. `./scripts/check_fake_guards.sh` boots every image across the matrix, including the unset-`APP_ENV` case and a normal no-fake boot; run it after touching either guard.
- **Fake calls record no tokens and no cost**, only `sf2_fake_llm_calls_total{tool}`, so `sf2_llm_cost_usd_total` is a record of real spend by construction. Verified both ways: 0 fake calls on the live stack, 0 cost on the faked one — and since Phase 9 step 2 that second half covers *every* OpenAI call, not just the ones that happened to be in tool servers (see the invariant below).
- **Every OpenAI call lives in an MCP tool server. This is an invariant, and it is enforced.** One layer holds the API key, the `FAKE_LLM` switch and `sf2_llm_cost_usd_total` together, so "measured" and "fakeable" are properties of *where a call is*, not of whether anyone remembered. Phase 9 step 2 established it by moving the lore planner out of `agents/narrative_director/` into knowledge-tools' **`plan_lore_search`**; the agent keeps the loop and the decision of when to stop, which is its own reasoning, and now imports no `openai` at all. `check_deploy_compose.py` rule 8 asserts that **only `story-tools`, `knowledge-tools` and `audio-tools` receive `OPENAI_API_KEY`** (proven mutant: adding it to narrative-director → exit 1), because the failure it guards against is silent — an LLM call in an agent breaks nothing, costs money, and appears in no dashboard.
  - *What it cost to learn:* step 1 reported "0 cost on the faked one", which was never measured, only assumed. The planner called `gpt-4o-mini` up to `MAX_ROUNDS` times per turn from above the metrics layer, so the "free" suite was buying real completions no metric could see. The stopgap was blanking the agent's key in `docker-compose.e2e.yml`; that line is now gone, because the call is finally *at* the layer the fake replaces.
  - Moving it also deleted the `CODE_CONTROLLED` scrubbing (`to_openai_tool` plus a second strip of what the model sent). Nothing replaced it: the planner's only output is a query string, so a tier is no longer *expressible*, let alone filterable. Tier filtering stays in `search_lore`, which the caller invokes with a tier the model never sees.
- The faked suite can only ever reach `progress_100`; `@live` is the only thing that exercises `turn_limit`. **Each tier covers one ending — don't collapse them.**

`PROGRESS_Phase8.md` is written, in the style of `PROGRESS_Phase7.md`. Those live **outside** the repo; don't commit them.

### Phase 9 step 1: production shape, locally — **done**
No AWS yet. What it established, all of which later steps must respect:

- **The allowlist is `{"development", "test"}`, at every layer.** `gateway/config.py`'s `required()` / `required_bool()` hand out a dev default only inside it; outside, the variable must be set or import raises. Errors name the variable and the `APP_ENV` value and **never a secret's value**. `JWT_SECRET` must be ≥32 chars. `REDIS_URL` is required in prod even though the turn lock fails open at runtime, because step 2's daily turn cap counts in Redis.
- **`COOKIE_SECURE` is strictly parsed** (`true`/`false` only — `yes` refuses to start), defaults to `true` outside dev, and `false` under production refuses to start.
- **Compose must not answer the guard's question for it.** `${APP_ENV:-development}` was bug J in YAML: it substituted a *permitted* value before the container started, so a host that never set `APP_ENV` disarmed every guard. All **ten** Python services now use `${APP_ENV:?...}` — the nine of Phase 9 step 1 plus `migrate`, added in step 3. **Never reintroduce `:-` here.** The old `check_fake_guards.sh` could not see this because every case ran `docker run`, which bypasses Compose entirely; there is now a section that goes **through Compose** with an `--env-file` lacking `APP_ENV`.
- **One `DATABASE_URL`**, not five `POSTGRES_*` parts — RDS needs `?sslmode=require` and parts can't express it (asyncpg 0.30 parses and validates it from the DSN).
- **No `.env` in the runtime path.** `load_dotenv()` is gone from the gateway; `scripts/seed_genres.py` and `create_tables.py` load it explicitly by path. All ten build contexts exclude `.env` / `.env.*`.
- **`web` is containerized and is the production entry point** (EB with Compose disables its own nginx). `API_ORIGIN` is read **twice, with two lifetimes**: the `/api/*` rewrite destination is baked into `.next/routes-manifest.json` at **build** time, so it is a build ARG; `src/lib/api/server.ts` reads it at **runtime**. Both default to `http://api:8000`. Standalone output excludes `.next/static` and `public/` — they are copied in explicitly. `server.js` binds `HOSTNAME`, which Docker sets to the container id, so the image sets `HOSTNAME=0.0.0.0`.
- **Three networks, in the base file so dev runs the same topology.** `edge` (web, api) · `backend` (api, 4 agents, 4 MCP servers, db, redis, prometheus) · `monitoring` (prometheus, grafana, api — **nothing else**). Prometheus scrapes over `backend`: putting the tool servers on `monitoring` would let any of them reach an anonymous-Viewer Grafana.
- **Prometheus and Grafana config lives in images**, not bind mounts — an EB bundle carries only the compose file, and a bind mount of a missing path yields an empty file rather than an error. Only `/var/lib/grafana` stays a volume; that is state.
- **`docker-compose.prod.yml` holds only differences.** `ports: !override` for web (**`!reset` followed by a list discards the list too**, which rendered web with no ports at all) and `!reset []` elsewhere; `build: !reset null` plus `${ECR_REGISTRY}/sf2-<svc>:${IMAGE_TAG}`; **literal** `APP_ENV: production` and `COOKIE_SECURE: "true"`.
- **`scripts/render_deploy_compose.sh` must keep `--no-interpolate`.** Without it the render bakes the real secrets into a file that then gets zipped and uploaded. `scripts/check_deploy_compose.py` asserts ten rules against the rendered artefact itself (including that **web publishes something**, defaulting to 80 for the ALB) and that `.env.example` documents every `${VAR}`. Every rule has a proven mutant.
- **`npm run e2e` has two targets now**: its own `next start` on 3100, and `E2E_BASE_URL=http://127.0.0.1:3002` against the container. Run both — the container is what production deploys, and only the second exercises the Dockerfile, the standalone output and the non-root user.

### Phase 9 step 2: spend guards — **done**
Three commits plus a root-cause fix. What it established:

- **Every OpenAI call lives in an MCP tool server**, and `check_deploy_compose.py` rule 8 enforces it: only `story-tools`, `knowledge-tools` and `audio-tools` may receive `OPENAI_API_KEY`. See the invariant above.
- **Two daily caps, both failing CLOSED.** `DAILY_TURN_CAP` (50 in prod) on admitted turns, enforced in the gateway; `DAILY_NARRATION_CAP` (10 in prod) on **TTS generations only**, enforced in audio-tools because only that layer can tell a paid cache miss from a free hit. Both count `sf2:cap:<cap>:<YYYY-MM-DD>` in **UTC**, site-wide, **admin included** — a stolen admin token must buy a bounded amount of credit.
- **The lock and the caps fail in opposite directions, on purpose.** `services/locks.py` fails **open**: losing the turn lock costs one duplicate turn and Postgres' `UNIQUE (game_id, turn_number)` still owns correctness, so refusing every turn to save cents would be the wrong trade. `services/spend_caps.py` fails **closed**: losing the counter means no limit at all, and an unbounded bill is not recoverable the way a duplicate turn is. Proven together — with Redis stopped, `sf2_redis_fail_open_total{operation="turn_lock"}` increments *and* the turn is still refused, graph never started.
- **One Lua script, atomic**: `INCR`, compare, `DECR` on refusal. 60 concurrent reservations against a cap of 50 admit exactly 50 and leave the counter at exactly 50.
- **The reservation sits inside `async with redis_lock(...)`, immediately before the graph call.** That single position is after the replay check (replays stay free), after the ended guard, after the lock (an in-flight duplicate gets 409 and pays nothing) and before any spend — **and it releases the lock on refusal by construction**, through the context manager's `finally`. A reservation is never refunded when the graph later fails: the money may already be gone, and refunding would let a failing pipeline retry forever.
- **SSE refuses before the stream starts**, as a plain 503 with `Retry-After` and `content-type: application/json`. That works because the handler already blocks on the task's first queue message before writing a byte — the same channel `lock_busy` uses for its 409. **503, not 429**: 429 says "you are going too fast" (about the client); this says the service is out of allowance until midnight, for everyone.
- **`spend_caps.py` is duplicated** across `gateway/services/` and `mcp_servers/audio_tools/` — separate build contexts with no shared parent. `./scripts/check_cap_twins.sh` asserts the copies are identical apart from the metrics import; run it after touching either.
- **Caps are configured, never defaulted in YAML.** `DAILY_TURN_CAP` / `DAILY_NARRATION_CAP` are bare `${VAR}` references with no `:-`, for the same reason as `APP_ENV` (bug J): a default in compose answers the fail-closed guard's question before the container starts. Parsing is strict — integer ≥ 1, and **`0` is refused rather than read as "unlimited"**.
- **`unwrap()` returns the tool's text, not a repr of the content list.** `result.content` is a list of content parts; interpolating it gave `[TextContent(type='text', text='…', annotations=None)]` in every gateway MCP error. Four agents still do this (`narrative_director` ×3, `ending_evaluator`, `character_director`); nothing parses them, so they were left.
- **The cap e2e spec is its own project with `dependencies: ["e2e"]`**, because `cap.spec.ts` sorts first and a global counter left at the cap would refuse every turn behind it. It reads the **live** cap from the api container and builds the key as `day_key()` does — never a hard-coded number.
- **Measured cost per turn is ~$0.0053** for an opening turn, of which the lore planner is 11%. See the budget table in `PROGRESS_Phase9.md` when it is written; `.env.example` carries the per-cap reasoning.

### Phase 9 step 3: deploy branch and image pipeline — **done**

Green on GitHub Actions: 14 images in ECR under one commit SHA, and the bundle
artefact passes the checker. Ten commits, this one included. What it
established:

**The branch is the boundary.** See the section at the top of this file. It is
not a workflow preference: the workflow triggers only on `deploy/aws-ec2`, every
job carries `if: github.ref == '...'`, and the OIDC trust policy's `StringEquals`
on the ref is the one that actually enforces it. The first two fail in seconds
with a legible skip; the third fails at the credential exchange. A push to `main`
cannot build an image, reach ECR or deploy, even by `workflow_dispatch`.

**Single host, chosen over the managed design.** One **t3.small in us-east-1**
runs the whole stack under Compose, with **Caddy terminating TLS** (Let's
Encrypt) and **Postgres and Redis as containers**. Audio stays on instance disk.
~$21/month against ~$70 for RDS + ElastiCache + ALB + Elastic Beanstalk.

  - **The managed design is a documented scale-up path, not deleted.** One DSN
    (`DATABASE_URL`, not five `POSTGRES_*` parts) is what makes it a swap rather
    than a rewrite: RDS needs `?sslmode=require` and parts cannot express it.
    `.env.example` frames both stores that way.
  - **Caddy's missing `encode` directive is load-bearing.** Next already gzips;
    re-compressing at the edge would undo the `no-transform` that is the only
    reason SSE survives `next start`. Caddy flushes `text/event-stream`
    immediately regardless of `flush_interval`, so no tuning was added — proven
    with timestamped `curl -N` on a real POST stream, through Caddy and direct,
    indistinguishable to the millisecond.
  - **HSTS is conditioned on the HOST, not on an environment flag**
    (`@public_host not host localhost *.localhost 127.0.0.1 ::1`), so there is no
    PRODUCTION variable to get wrong, and a rehearsal on `localhost` cannot
    poison a browser that also loads `next dev` on 3001. `max-age=31536000`, **no
    `includeSubDomains`** and **no `preload`** (compiled into browser binaries;
    removal takes months). Proven both ways on one image with `SITE_DOMAIN` the
    only difference.
    - The reason given for dropping `includeSubDomains` **used to be wrong**, and
      the domain change surfaced it: the note said the parent domain has
      subdomains this project does not serve. HSTS is scoped to the host that
      **sent** it and to names **beneath** that host, so it never reached
      `hossein.ca`'s siblings and does not reach `hpnejatian.com`'s. The real
      reason is that there are no names beneath `whimsywrite.hpnejatian.com`
      today, so the directive would commit names that do not exist yet to
      https-only for a year, irrevocably from the server side.
  - **`ENTRYPOINT` resets the base image's `CMD`.** The first caddy container
    exited 0, logged nothing, and was absent from `ps`. The Dockerfile restates
    `CMD` and the entrypoint refuses when `$#` is 0.

**CI authenticates by OIDC. No AWS access key in GitHub, ever.** A key pair in
GitHub secrets is a long-lived credential in a third party's database, readable
by any workflow the repository gains and surviving every compromise until someone
notices. The only stored configuration is `AWS_ROLE_ARN`, a repository
**variable** — an identifier, not a secret. The role grants nine ECR actions on
`repository/sf2-*` only, plus `GetAuthorizationToken`, which is not
resource-scopeable.

  - **The `sub` is ID-qualified**, and CloudTrail is how that was found. The full
    diagnosis, the `aws cloudtrail lookup-events` command and the consequences are
    in the section at the top of this file. Short version: the first run failed
    with `Not authorized to perform sts:AssumeRoleWithWebIdentity`, the GitHub
    logs name no claim, and CloudTrail showed GitHub presenting
    `repo:<owner>@<owner_id>/<repo>@<repo_id>:ref:...`. Numeric ids are permanent
    and cannot be re-registered after a rename, so pinning them is better than
    pinning names, not a workaround.
  - **`infra/aws/github-subject.sh` is the one derivation**, shared with step 4's
    deploy role (`environment:production`), so the two roles cannot drift.
  - **`check_trust_policy.py` runs on the RENDERED document before AWS sees it**,
    with `--expect-sub`. Shape alone cannot catch an id that is well-formed and
    wrong; only the apply-time comparison against the live API can.

**Images are tagged only by full commit SHA, and ECR tags are IMMUTABLE. No
`latest`.** Rollback is then a tag change to a tag that still means what it meant.
`provenance: false` and `sbom: false` on build-push-action are not cosmetic: with
either on, BuildKit pushes an image *index* whose children are untagged, and the
lifecycle rule's "expire untagged after 1 day" would collect the pieces the index
points at — a day after a green deploy, on the next `docker compose pull`, looking
like registry corruption.

  - **The matrix is DERIVED from `docker-compose.yml`** by `scripts/build_matrix.py`,
    and cross-checked against `docker-compose.prod.yml` in both directions: built
    but never pulled, and pulled but never built. A hand-written matrix is a
    second place to forget a service.
  - **The bundle substitutes `ECR_REGISTRY` and `IMAGE_TAG` and nothing else**
    (`envsubst '${ECR_REGISTRY} ${IMAGE_TAG}'`). `check_deploy_compose.py --bundle
    … --against <render>` asserts both halves. The comparison must be against the
    *render*, not the compose sources: variables `prod.yml` overrides are absent
    from the render anyway, and comparing to the sources flagged four of them
    falsely. B2 checks **absence of a reference**, never presence of a secret —
    the checker must never be handed a secret's value.
  - **Every third-party action is pinned to a full commit SHA**, version in a
    comment. `amazon-ecr-login`'s `v2.2.1` is an *annotated* tag, so the SHA
    `git ls-remote` returns is the tag object, not the commit; the pin is the
    dereferenced commit.

**The schema is created by the stack, not by hand.** A one-shot `migrate`
service in the **base** compose file, which `api` and `character-tools` wait on
with `service_completed_successfully`, so development, CI and production
bootstrap by one path.

  - **This is what CI found.** Every registering test failed in 1.4s; the api log
    said `relation "users" does not exist`. Nothing in the stack had ever created
    the schema — it worked on every developer machine because `create_tables.py`
    and `seed_genres.py` had been run **by hand**, months earlier, against a
    volume that then persisted. The gap was invisible precisely where it
    mattered: a fresh volume. CI was the first one this project had ever seen,
    and production's first deploy was next. So the fix belonged in the stack, not
    in CI.
  - **The DDL has exactly one copy**, in `gateway/migrations/*.sql`.
    `create_tables.py` reads those files; `seed_genres.py` delegates to it. The
    genre seed is `INSERT … SELECT … WHERE NOT EXISTS`, one statement per genre,
    so two migrate containers racing cannot both see "absent" and both insert.
  - **Safe on every deploy, and checked.** `migrate.py` refuses any file
    containing `DROP`, `TRUNCATE` or `DELETE FROM` **before it opens a
    connection**. The pattern is statement-initial, because `ON DELETE CASCADE`
    appears three times in the schema and a bare `DELETE` match would reject the
    thing it protects. All files apply in **one transaction** — Postgres has
    transactional DDL, so a failure halfway leaves the database as it was.
  - **It runs with `DATABASE_URL` and nothing else**, which is why it is its own
    image rather than `command:` on `sf2-api`. `Settings` is a plain class whose
    body executes on import, so importing `gateway.config` would have forced the
    migration container to be handed `JWT_SECRET`, `REDIS_URL` and
    `DAILY_TURN_CAP`. That is why the fail-closed primitives moved to
    **`gateway/env.py`** — a pure move, re-exported from `config.py`, with
    `check_fake_guards.sh` at 61/61 unchanged as the evidence. The alternative was
    a third copy of the `{development, test}` allowlist, which is the one thing
    in this project that must not be copied.
  - **It seeds NO users and no admin.** A migration that creates an admin means
    every deploy ships a known account, and a known admin on a public
    open-registration site is the one thing the spend caps cannot bound. Proven
    empirically: a database migrated and never registered against has `users=0`.
    The `p7-*` users and any real admin are step 7.
  - Not `python -I`: isolated mode drops the working directory from `sys.path`,
    so the flag meant to stop something shadowing `gateway.env` stopped it being
    importable at all (`No module named 'gateway'`).

**`check_deploy_compose.py` now has 14 rules plus 2 bundle rules, and three
INVERTED in this step** — caddy is the only publisher (80 and 443, host port
equal to container port), and caddy, db, redis and migrate **must** start under
the default profile. Rule 13 asserts the half that actually failed: a migrate
service nobody depends on runs in parallel with the gateway and the first request
still arrives before `users` exists. Every rule has a proven mutant.

**Re-running the infra scripts.** All idempotent; Hossein runs every one after
reading it.

```fish
./infra/aws/ecr.sh --dry-run          # prints every AWS command, runs none
./infra/aws/ecr.sh                    # 14 repositories, IMMUTABLE, scanOnPush
./infra/aws/github-oidc.sh --dry-run
./infra/aws/github-oidc.sh            # provider + role + inline policy

./infra/aws/scan_report.sh            # per-image CVE counts for HEAD's tag
./infra/aws/scan_report.sh <40-hex>   # or a specific pushed commit
```

  - `ecr.sh` derives its repository list from `docker-compose.prod.yml`, so adding
    a service means re-running it — `sf2-migrate` was the 14th.
  - **`check_lifecycle_policy.sh` runs before any AWS call, `--dry-run`
    included.** The real run once failed after creating `sf2-api`: ECR rejected a
    273-character rule description (limit 255), leaving one repository without a
    policy and twelve absent. A dry run that cannot tell you the real run will
    fail is a dry run that only checks spelling. It also asserts ≤50 rules, unique
    priorities, and `tagStatus: any` last — which this policy depends on, since
    40-hex SHAs share no prefix and a `tagged` rule needs a `tagPrefixList`.
  - `github-oidc.sh` calls `gh api` **even under `--dry-run`** (announced,
    read-only, not AWS), because the ID-qualified subject is the point of the dry
    run and there is no name-only form to fall back to.
  - **`scan_report.sh` is read-only by construction**: its only AWS call is
    `ecr describe-image-scan-findings`, which reads a result `scanOnPush` already
    produced. No `start-image-scan`, nothing mutating, so it is safe after every
    deploy. It reports and always **exits 0** — a CVE in a base image is
    information for a human deciding whether to bump it, and turning it into a
    deploy gate is a separate decision about which severities block, needing a
    dependency scanner too. **ECR basic scanning sees OS packages only**, not
    Python or npm, so a clean report means the base images are current, not that
    the application is clean.

**`scripts/render_deploy_compose.sh` must keep `--no-interpolate`.** Unchanged
from step 1 and still the sharpest edge here: without it the render bakes real
secrets into a file that then gets zipped and uploaded.

**Base images are pinned by DIGEST, patched at build time, and bumped by
Dependabot.** `SECURITY.md` carries the findings, the reachability argument for
each and the two scanner gaps; this is the engineering shape:

- **Five distinct bases under fourteen images**: `python:3.12-slim` (Debian 13
  trixie) ×10, `node:22-alpine` (Alpine 3.25.1), `caddy:2.11.9-alpine` and
  `grafana/grafana:13.4.0` (**both Alpine 3.24.4**, which is why those two
  report identical counts), and `prom/prometheus:v3.17.0`. **Read a scan report
  by base image, not by image** — 23 critical across 14 images was three bases.
- **Every `FROM` carries `@sha256:…` with the tag in a comment.** A floating tag
  is the opposite of the discipline one layer out, where our own images are
  tagged by commit SHA precisely so a deploy says what it runs. web pins all
  **three** stages to one digest, so a long build cannot compile against one
  base and run on another.
- **A digest pin with nothing proposing the bump is worse than a floating tag** —
  the image stops receiving upstream security rebuilds and nobody notices.
  Hence `.github/dependabot.yml`, **`target-branch: deploy/aws-ec2`** because
  `main` is frozen and a PR against it could not build, reach ECR or deploy.
  Major bumps are ignored on purpose: Alpine 3.24→3.25 or Grafana 13→14 is a
  decision, not a routine green PR.
- **Build-time upgrades, with the trade-off named**: `apt-get upgrade` (Debian)
  and `apk upgrade --no-cache` (Alpine wrappers) make the build less
  byte-reproducible, and that is acceptable only because the **pushed** image is
  immutable and SHA-tagged, so a *deploy* is still exactly pinned; it is the
  rebuild that may differ. Grafana needs `USER root` → `USER 472` (by number —
  the uid owns `/var/lib/grafana`), and web's `apk upgrade` must precede
  `USER node`.
- **`prom/prometheus` cannot be patched at all**: busybox base, no package
  manager, uid 65534. v3.17.0 is already the newest release, so there is nothing
  to move to and the finding is documented rather than fixed.
- **`pull: true`** is set, with its scope stated honestly in the workflow: once
  every `FROM` is digest-pinned it no longer decides *which* base you get. It is
  kept because it costs nothing and matters the day someone un-pins one.

### Phase 9 step 4: the host, the deployment and the operator scripts — **done**

**Live at https://whimsywrite.hpnejatian.com.** One `t3.small`
(`i-0d5a3b192851648d3`) in `us-east-1`, Elastic IP `44.217.115.78`, release
`69d30e8`, with **Caddy terminating TLS** and **Postgres, Redis, Prometheus and
Grafana as containers beside the application** — **16 services** under one
Compose project named `sf2`: the 14 images this repository builds, plus upstream
`postgres` and `redis`. One of the 14 is `migrate`, a one-shot that exits 0 and
which `api` and `character-tools` wait on with
`service_completed_successfully`, so development, CI and production create the
schema by the same path.

`infra/aws/README.md` is the long form: every resource, every setting and the
reason for each. What follows is the shape, the parts a later change must not
break, and the commands to operate it.

#### The single host, and the managed design it was chosen over

| | this | the managed design |
|---|---|---|
| compute | one t3.small under Compose | Elastic Beanstalk, Compose platform |
| database | `postgres` container on the instance's 30 GB encrypted gp3 root volume | RDS |
| cache / locks | `redis` container | ElastiCache |
| TLS | Caddy, Let's Encrypt, in a container | ALB + ACM |
| audio | instance disk | EFS or S3 |
| **cost** | **~$21/month** | **~$70/month** |

The managed design is a **documented scale-up path, not a deleted idea**, and one
decision is what keeps it a swap rather than a rewrite: **one `DATABASE_URL`**,
not five `POSTGRES_*` parts. RDS needs `?sslmode=require` and parts cannot
express it, so a move is a new parameter value and nothing else. `.env.example`
frames both stores that way.

What the single host genuinely costs: there is **no redundancy**. A failure of
the hardware under it is covered by the `StatusCheckFailed_System` alarm's
`recover` action, which keeps the instance id and the Elastic IP so DNS never
changes; a failure *inside* the guest is not, and is deliberately not — `recover`
fixes none of those and would reboot in a loop. The answer to losing the host is
the nightly backup and a relaunch, which is why the restore drill exists and is
run rather than assumed.

#### The pipeline: five jobs, three of them with no AWS credentials at all

```
push to deploy/aws-ec2
  -> verify     repository-only checks, the build matrix, tsc, lint   (no AWS)
  -> e2e        the faked stack, 10 tests, then "nothing was bought"  (no AWS)
  -> images     14 images, built and pushed             (push role: ref sub)
  -> bundle     render + envsubst of exactly two variables (no AWS)
  -> deploy     upload to S3, then SSM        (deploy role: environment sub)
       |
       +- MANUAL APPROVAL -- `environment: production` names a reviewer
       +- the INSTANCE pulls, writes .env, replaces the stack, smoke-tests
```

- **Images are tagged only by full commit SHA; ECR tags are IMMUTABLE; there is
  no `latest`.** Rollback is a tag change to a tag that still means what it
  meant.
- **Every base image is pinned by digest** and patched at build time, bumped by
  Dependabot against this branch. See `SECURITY.md`.
- **CI never connects to the host.** It writes to S3 and asks SSM to run a
  command; the instance fetches what it needs with its own role. That is why the
  security group has no port 22 and no CI address range in it.
- **`deploy.sh` is uploaded per release, not installed on the host**, so a
  rollback runs the deploy logic *from the commit it is rolling back to*.

#### Two OIDC roles, because `environment:` changes the subject

| role | subject suffix | when |
|---|---|---|
| `sf2-github-actions-ecr` | `ref:refs/heads/deploy/aws-ec2` | every push, unattended |
| `sf2-github-actions-deploy` | `environment:production` | only after approval |

A job with an `environment:` presents `...:environment:production` as its OIDC
subject **instead of** the branch ref — not as well as. So the push jobs cannot
assume the deploy role and the deploy job cannot assume the push role, and the
approval is not a setting the workflow could bypass by editing itself: remove
`environment:` and the credential exchange fails. A single role trusting both
strings would be **assumable from a plain branch push**, and the gate would still
appear in the GitHub UI while protecting nothing.

Both subjects are **ID-qualified** —
`repo:<owner>@<owner_id>/<repo>@<repo_id>:<suffix>` — derived in one place by
`infra/aws/github-subject.sh`, so the two roles cannot drift. **CloudTrail is
how that was found**; the diagnosis and the `aws cloudtrail lookup-events`
command are at the top of this file, and they are the thing to reach for the
next time a credential exchange fails with an error that names no claim.

#### Access: SSM only, and the containers cannot reach the instance role

**There is no SSH and no port 22**, inbound or in the security group.
Administration is `aws ssm start-session`: the agent dials out, access is an IAM
decision rather than an `authorized_keys` file, and every session is logged in
CloudTrail against a named principal.

The instance role can read every SecureString under `/sf2/prod`, so a container
reaching the metadata service would turn the blast radius of a web bug into the
blast radius of the AWS account. Two launch settings prevent it:
`HttpTokens=required` (IMDSv1's plain GET is refused, so an SSRF that can only
make a GET gets nothing) and **`HttpPutResponseHopLimit=1`** (a container's
packets cross the Docker bridge, which costs the one hop the token response has).

**Proven on the host, 2026-12-23**, not inferred:

```
host: token OK, role sf2-instance readable        IMDSv1 -> HTTP 401
inside the running api container: token=ERR_TimeoutError  v1=HTTP_401
```

Re-run it with `sudo /opt/sf2/bin/imds-proof.sh`. It is read-only and prints
only the *size* of any credential it fetches — an access key id in output that
SSM stores would be the exact leak the script is about. `check_imds_proof.sh`
asserts that the proof cannot report a pass because a probe tool is **absent**,
which is a bug it has already had once.

#### Secrets: Parameter Store, and how a rotation works

Fourteen parameters under `/sf2/prod`, eight of them SecureString. They reach
the host **only** as `/opt/sf2/releases/<sha>/.env`, mode 600 root:root, written
under `umask 077`, never passed as an argument and never echoed into the log SSM
stores.

```fish
./infra/aws/put-secrets.sh --list              # names, types, versions. No values.
./infra/aws/put-secrets.sh --only JWT_SECRET   # prompts; then redeploy
```

**A rotation takes effect on the next release**, because the instance reads
parameters at deploy time rather than continuously — so the old value stays live
until then, which is a property to rely on rather than a gap. Rotating a password
whose DSN is derived from it rewrites both; `--only POSTGRES_PASSWORD` refuses
rather than writing half the change.

Values are validated **twice, at two different events**: `put-secrets.sh` at the
prompt, and `deploy.sh` on what actually came back, from the file Compose will
read. Both source the same `infra/aws/validate-params.sh`, uploaded with the
release, and `deploy.sh` refuses to deploy if it is missing.

`APP_ENV` and `COOKIE_SECURE` are **not stored**. They are literals in
`docker-compose.prod.yml`, because an environment that can be set wrongly will
be, and those two decide whether dev defaults are permitted and whether the
session cookie may travel in clear.

#### Backups, and the drill that proves they restore

Nightly at **03:17 UTC** (`sf2-backup.timer`, `Persistent=true`, five-minute
jitter): `pg_dump | gzip`, uploaded to `backups/`, expired by the bucket's
lifecycle rule after 30 days so retention lives in one place. Installed by
`deploy.sh` on a **successful** release, not by user data — user data runs once
ever, so a mistake in a timer installed there is only fixable by replacing the
host.

**The backup is judged on the artefact, not on an exit code.** `pg_dump`'s status
is lost to the `| gzip`, so the script asserts the gzip decompresses, is over
1000 bytes, and contains `CREATE TABLE` or `COPY` — which is what catches a dump
taken while the `db` container was down, a perfectly valid, perfectly empty gzip.

First production backup: `backups/sf2-20261223T195449Z.sql.gz`, uploaded and
size-verified against S3. **The restore drill passed on it** — users 1, games 1,
turns 7, genres 3 — restoring into a throwaway container with no shared network,
no published port, a password that lives only in that process, and **no volume at
all**, so `docker rm` takes the data with it.

#### Promoting an admin

There is **no route that grants a tier**, deliberately: an endpoint that could
make an admin would be the most valuable target on a site with open
registration, and the spend caps are the only thing bounding what a stolen admin
token can buy. So it is one statement, by hand, against the live database.

```fish
aws ssm start-session --target i-0d5a3b192851648d3 --region us-east-1
# then, on the host:
sudo -i
cd /opt/sf2/current
docker compose --env-file .env -f docker-compose.yml exec -T db \
    psql -U postgres -d storyforge \
    -c "UPDATE users SET tier='admin', updated_at=NOW() WHERE email='<address>'"
docker compose --env-file .env -f docker-compose.yml exec -T db \
    psql -U postgres -d storyforge -tAc "SELECT email, tier FROM users WHERE tier='admin'"
```

Two things about that, both of which matter:

- **`start-session`, not `send-command`.** SSM stores a Run Command's parameters
  and its output, readable by anyone holding `ssm:GetCommandInvocation`. A
  `send-command` carrying this SQL would write a real user's email address into
  that history, where it long outlives the one-off it was part of.
- **The new tier does not apply until the user signs in again.** `tier` is a
  claim in the JWT and `get_current_user` reads it from the token on every
  request, never from the database, so an existing cookie keeps saying `free`
  for up to `JWT_EXPIRY_HOURS` (24). Log out, log in; the admin link then
  appears. This is the same property the **Redis JWT denylist** on the Phase 10
  list would address from the other direction.

Verified: with the account promoted, `/admin` renders live Grafana panels
through the admin-gated gateway proxy, and Grafana has no published port of its
own.

#### Production lore

`whimsywrite-lore` holds **36 chunks, 12 per genre**, in a namespace per genre,
loaded from `lore/` by `scripts/embed_lore.py` and nothing else — no probe
vectors, no leftovers from a test. The count is reproducible offline, which is
why it is worth stating:

```fish
scripts/venv/bin/python scripts/embed_lore.py --dry-run   # 36 chunks across 3 genres
```

`PINECONE_INDEX` is **not** in Parameter Store and must not be: it is read only
by `create_index.py` and `embed_lore.py`, which are developer tooling run by
hand. Requiring it would refuse every deploy, including a rollback, with a
message blaming Parameter Store. The production load is therefore an explicit
environment override on the command line, with `--dry-run` first — it prints
every chunk and writes nothing.

#### What step 4 added to the checkers

Everything below runs with no AWS credentials and no stack, except where noted.

| Script | Asserts |
|---|---|
| `infra/aws/check_params.py` | 8 rules: Parameter Store, `.env.example` and the rendered bundle agree three ways, including that `deploy.sh`'s own `REQUIRED_PARAMS` matches `params.sh` |
| `infra/aws/check_iam_policies.py` | 9 rules on all three inline policies: no wildcards, `Resource: "*"` only where AWS leaves no choice and only with a condition, `ssm:SendCommand` confined to `tag:Project=sf2` |
| `infra/aws/check_s3_lifecycle.sh` | the bucket's retentions as well as the limits — a lifecycle rule is a standing instruction to delete data |
| `infra/deploy/check_imds_proof.sh` | the IMDS proof cannot pass because something is **absent** (6 scenarios) |
| `infra/deploy/check_deploy.sh` | `deploy.sh` end to end against stubbed aws, docker, curl and systemctl (7 scenarios, 65 assertions). **Needs a root-equivalent namespace, so it is run by hand, not in `verify`** |

`scripts/check_deploy_compose.py` is now **15 rules plus 2 bundle rules** (14
after step 4; Phase 10 added rule 15, the restart policies); rule 14 pins the
Compose project name to `sf2`, which is what makes `up` from a new
release directory *replace* the running stack instead of starting a second one
beside it with empty volumes.

#### Scanning, and what it does not see

```fish
./infra/aws/scan_report.sh                     # per-image CVE counts for HEAD's tag
./infra/aws/scan_report.sh --detail sf2-api <sha>
```

Read a report **by base image, not by image**: ten of the fourteen are the same
`python:3.12-slim`, so its findings are counted ten times. `scan_report.sh` is
read-only by construction — its only AWS call reads a result `scanOnPush`
already produced — and **always exits 0**, because a CVE in a base image is
information for a human deciding whether to bump it, and turning it into a
deploy gate is a separate decision needing a dependency scanner too. **ECR basic
scanning sees OS packages only**, not `requirements.txt` or `package-lock.json`.
`SECURITY.md` carries the residual rows, the reachability argument for each, the
measured IMDS result, and the three things a scan cannot tell you — no fixed-in
data, no dependencies, and nothing at all about how the image is run.

## Runbook: the production host

Everything here needs AWS credentials for `us-east-1` and nothing else — no SSH
key, no VPN, no bastion. `i-0d5a3b192851648d3` is the instance; targeting is by
**tag** wherever SSM allows it, because a replaced instance (the `recover`
action, or a relaunch) is then reached without editing anything.

Blocks that begin with `aws` or `./infra/...` run **on the laptop**, where the
shell is fish. Anything after `sudo -i`, and anything under `/opt/sf2`, runs
**on the host**, where it is bash.

**Deploy.** Push the branch; approve the run.

```fish
git push origin deploy/aws-ec2
# GitHub -> Actions -> images -> the `deploy` job waits for a reviewer
```

Nothing before `deploy` can touch the host, and `deploy` cannot start without a
human.

**Do not re-run the whole workflow on a commit that has already been pushed.**
ECR tag mutability is `IMMUTABLE`, so `images` fails with
`ImageTagAlreadyExists` — which is the setting working, not a fault. Use GitHub's
**Re-run this job** on `deploy` alone: its `needs` and the bundle artefact are
still satisfied from the original run. If the run itself is gone, deploy by hand
through SSM, below.

**Deploy by hand**, exactly as CI does it, when the workflow itself is the
problem:

```fish
aws ssm start-session --target i-0d5a3b192851648d3 --region us-east-1
sudo -i
# /opt/sf2/bin/deploy-<sha>.sh is left behind by whichever run last deployed
# that SHA. For any other SHA, fetch it the way CI does -- the script that
# deploys a commit is the script FROM that commit:
ACCT=$(aws sts get-caller-identity --query Account --output text)
aws s3 cp s3://sf2-$ACCT-us-east-1/deploy/<sha>/deploy.sh /opt/sf2/bin/deploy-<sha>.sh \
    --region us-east-1
chmod 0755 /opt/sf2/bin/deploy-<sha>.sh
/opt/sf2/bin/deploy-<sha>.sh <sha> --dry-run   # prints every mutating command
/opt/sf2/bin/deploy-<sha>.sh <sha>
```

The Session Manager shell is bash, not fish, so the `$()` above is bash's.

**Roll back.** A rollback is a deploy of an older SHA, and it needs no network:
that release directory still holds its own compose file and its own `.env`, and
the images are still in the local Docker cache — which matters, because the
failure being recovered from may be S3, Parameter Store or ECR itself.

```fish
ls /opt/sf2/releases                      # the last 15 are in ECR; these are on disk
readlink /opt/sf2/current                 # what is live now
cd /opt/sf2/releases/<older-sha>
sudo docker compose --env-file .env -f docker-compose.yml up -d --remove-orphans
sudo ln -sfn /opt/sf2/releases/<older-sha> /opt/sf2/current
```

`deploy.sh` does this itself when a release fails its own smoke test, and leaves
`current` untouched; the two commands above are for rolling back a release that
came up and is *wrong*.

**Open a shell.**

```fish
aws ssm describe-instance-information --region us-east-1 \
    --filters Key=InstanceIds,Values=i-0d5a3b192851648d3 \
    --query 'InstanceInformationList[].[PingStatus,AgentVersion]' --output table
aws ssm start-session --target i-0d5a3b192851648d3 --region us-east-1
sudo -i; cd /opt/sf2/current
docker compose --env-file .env -f docker-compose.yml ps -a
docker compose --env-file .env -f docker-compose.yml logs --tail 100 api web caddy
```

`ps -a`, not `ps`: a one-shot that exited and a container that died during
startup are both invisible to `ps` and are exactly what you need to see. An
**empty** `describe-instance-information` list means the agent has not registered
yet — wait, it is not broken.

**Rotate a secret.**

```fish
./infra/aws/put-secrets.sh --list                   # no values are ever printed
./infra/aws/put-secrets.sh --only <NAME>
# then redeploy: the instance reads Parameter Store at deploy time, not continuously
```

**Back up now.**

```fish
sudo /opt/sf2/bin/backup.sh --dry-run
sudo /opt/sf2/bin/backup.sh
systemctl list-timers sf2-backup.timer              # is the nightly one armed
journalctl -u sf2-backup.service -n 50              # did last night's run work
```

**Restore drill.** Do this after any change to the schema or to Postgres' major
version, and at least whenever you want to keep believing in the backups.

```fish
sudo /opt/sf2/bin/restore-drill.sh                  # newest backup in S3
sudo /opt/sf2/bin/restore-drill.sh /path/to/a.sql.gz
```

It restores into a throwaway container that cannot reach production, asserts
`users`, `games` and `turns` exist, prints row counts, and requires at least one
seeded genre — a dump that restores but has no genres is not a database this
application could serve from.

**Prove the container boundary.**

```fish
sudo /opt/sf2/bin/imds-proof.sh
```

**The alerting.** The relay runs every minute under `sf2-alerts.timer`; these
are the by-hand forms. `--status` and `--dry-run` send nothing.

```fish
sudo /opt/sf2/bin/alert-relay.py --status     # what is firing, what is blind
sudo /opt/sf2/bin/alert-relay.py --dry-run    # every check, printing what it would send
sudo /opt/sf2/bin/alert-relay.py --test       # one test email to sf2-alarms
systemctl list-timers sf2-alerts.timer
journalctl -u sf2-alerts.service -n 50
```

An alert that is **frozen** rather than resolved is the relay saying it cannot
see, not that nothing is wrong: `--status` lists which check went blind. To see
the whole path work, stop the Prometheus container for about seven minutes and
start it again — expect one alert email and one resolved email, with no effect
on readers.

**Scan report.** Read-only, exits 0 whatever it finds.

```fish
./infra/aws/scan_report.sh <40-hex>
./infra/aws/scan_report.sh --detail sf2-api <40-hex>
```

**Before pushing anything**, the whole local suite, none of which touches AWS:

```fish
./scripts/render_deploy_compose.sh                       # renders, then checks
python3 -I scripts/check_deploy_compose.py deploy/docker-compose.yml
python3 -I infra/aws/check_params.py deploy/docker-compose.yml
python3 -I infra/aws/check_iam_policies.py
python3 -I infra/aws/check_trust_policy.py --kind push   infra/aws/gha-trust-policy.json
python3 -I infra/aws/check_trust_policy.py --kind deploy infra/aws/gha-deploy-trust-policy.json
./infra/aws/check_lifecycle_policy.sh
./infra/aws/check_s3_lifecycle.sh
./scripts/check_cap_twins.sh
./scripts/check_alerts.sh                                # promtool, from the pinned image
python3 -I infra/deploy/test_alert_relay.py
./infra/deploy/check_release_files.sh
./infra/aws/heartbeat-alarm.sh --dry-run
./infra/deploy/check_imds_proof.sh
./infra/deploy/check_deploy.sh                           # needs unshare -r; run by hand
./scripts/check_fake_guards.sh                           # boots every image; slow
cd web; npx tsc --noEmit; npm run lint; npm run e2e
```

## Phase 10: the last phase — **done**

Four parts, nine commits. **The project is finished.** What shipped:

1. **Two fixes to the live site.** Every production service now carries
   `restart: unless-stopped` (nothing did, so a reboot — including the
   `recover` action — left the site down), and `wait_for_containers` needs four
   consecutive good polls with no RestartCount change, because a restart policy
   makes a crash-looping container report `running` between crashes. The
   gateway's vulnerable packages moved together: 36 known vulnerabilities in
   `pyjwt` and `starlette` before, none after.
2. **Alerting**, below.
3. **A README** a reader can start from, with a rendered architecture diagram
   and a screenshot. It was a raw Mermaid dump of the LangGraph nodes.
4. Close-out: this section, `SECURITY.md`, and release files chmod 0700.

### Alerting: Prometheus evaluates, the host delivers

Nine rules in `monitoring/alerts.yml`, baked into the Prometheus image and
validated by `promtool check config` AT BUILD TIME — the run-time failure is
silence, because Prometheus loads a rule file it cannot parse as zero rules and
starts cleanly.

**Not Alertmanager, and the reason is structural.** To email anything it would
need AWS credentials, and `HttpPutResponseHopLimit=1` deliberately keeps
containers away from the instance role. Raising the hop limit turns a web bug
into an AWS-account bug; storing a key in a container is what the OIDC pipeline
exists to avoid. So `infra/deploy/alert-relay.py` runs on the host, every
minute, under `sf2-alerts.timer`. It also sees four things no container can:
disk, memory, the backup marker, and containers Prometheus does not scrape.

Things later work must not undo:

- **Every threshold is a half-integer.** `increase()` extrapolates to the window
  edges, so two events in fifteen minutes evaluate to about 2.1. `> 2` would be
  satisfied by ONE event whose extrapolation rounded up; `> 1.5` means two or
  more. `> 1` and `> 1.5` differ on exactly the case each alert is about.
- **The three exclusions are load-bearing**, and each has a proven mutant. A cap
  refusal is a deliberate 503 and a refused narration is also counted as an
  `audio_tools` error, so without them the budget working looks like an outage.
  `NarrationFailing` SUBTRACTS the narration cap refusals; that rule is what
  lets the other two exclude narration without losing it.
- **`SpendAboveBudget` needs `or vector(0)` on each half.** `sum()` over a
  metric with no series returns an EMPTY vector, and empty plus anything is
  empty — the LLM and TTS metrics live in different services, so "one has no
  series yet" is normal on a fresh deploy and the rule could otherwise never
  fire. The same trap bites `NarrationFailing`'s subtraction, which is safe only
  because `gateway/metrics.py` pre-initialises all four (cap, reason) pairs.
- **The dependency label is not the service name.** `narrative_director` vs
  `narrative-director`; annotations use `reReplaceAll "_" "-"`. Found by reading
  a delivered email, not the YAML.
- **A CHECK THAT COULD NOT LOOK NEVER RESOLVES ITS ALERTS.** It freezes them and
  after five minutes raises an alert about itself. One deliberate exception: the
  site check, where failing to reach the site IS the finding.
- **State is saved only AFTER a successful publish**, so a failed SNS call is
  retried rather than swallowed. And **a pass that cannot publish sends no
  heartbeat**, so a blind relay trips the CloudWatch alarm instead of reporting
  that it is alive while dropping everything.
- `cloudwatch:PutMetricData` has NO resource type, so the namespace condition is
  the only scope there is. `check_iam_policies.py` rule 9 checks the key AND the
  value — a condition on an unrelated key satisfies `NEEDS_CONDITION` while
  narrowing nothing, and nothing would look wrong.
- **`heartbeat-alarm.sh` refuses until a heartbeat has arrived.** An alarm on a
  never-written metric goes straight to ALARM under `--treat-missing-data
  breaching` and emails that the monitoring is down on a deployment where it was
  never switched on — indistinguishable from the real thing.

```fish
./scripts/check_alerts.sh                      # promtool + every alert is covered
python3 -I infra/deploy/test_alert_relay.py    # 64 assertions, injected clock
./infra/deploy/check_release_files.sh          # the upload list and RELEASE_FILES agree
./infra/aws/heartbeat-alarm.sh --dry-run
```

On the host:

```fish
sudo /opt/sf2/bin/alert-relay.py --status      # what is firing, what is blind
sudo /opt/sf2/bin/alert-relay.py --test        # one test email
sudo /opt/sf2/bin/alert-relay.py --dry-run     # every check, nothing sent
systemctl list-timers sf2-alerts.timer
journalctl -u sf2-alerts.service -n 50
```

### What is still open

Not deferred for lack of time — each is a decision, and the reason is the most
useful thing known about it.

### Operations

- **Terraform (or CDK) for `infra/aws/`.** Deliberately not done: there are a
  handful of resources, all created once, and the thing that actually needs to be
  reviewable is *what the trust policy permits* — which reads better as 20 lines
  of JSON with a checker beside it than as HCL plus a state file nobody else can
  apply. It becomes right the moment there is a second environment, because then
  the question changes from "is this policy correct" to "are these two the same".
- **`migrate` keeps no record of what it has applied.** It re-applies every
  `.sql` file on every boot, which is safe only because every statement is
  `IF NOT EXISTS` or `WHERE NOT EXISTS` — and the destructive-statement guard
  (`DROP`, `TRUNCATE`, `DELETE FROM`, matched statement-initially) is what keeps
  that true, by refusing anything that could not be re-run. The right trade at
  two files: a `schema_migrations` table is a second thing to get right, and a
  mis-recorded row is harder to recover from than a redundant
  `CREATE TABLE IF NOT EXISTS`. **It stops being the right trade at the first
  one-way data change** — a backfill, a column rename, a constraint added to
  existing rows — none of which can be made idempotent by construction. At that
  point **add the ledger, do not weaken the guard**.
- **`cap.spec.ts` hard-codes the default Compose project.** Its `compose()`
  helper shells out with `-f docker-compose.yml -f docker-compose.e2e.yml` and no
  `-p`, so under any other project name it reports `service "api" is not running`
  and the two cap tests fail while all eight e2e tests pass. CI uses the default
  project, so nothing is broken today — but the next person who reaches for an
  isolated project loses the same twenty minutes.
  `COMPOSE_PROJECT_NAME=ci-repro npm run e2e` is the workaround; the fix is one
  `-p ${process.env.COMPOSE_PROJECT_NAME ?? "sf2_prototype"}` in the helper.
  `alert-relay.py` hit the same wall in Phase 10 and took the fix:
  `SF2_COMPOSE_PROJECT` defaults to `sf2` and is overridable, which is what let
  the relay be proven against the development stack rather than against stubs.
- **`audio_cache` exists in the dev database and is deliberately not migrated.**
  Five columns, zero rows, and the only mention anywhere is
  `StoryForge2_Project_Spec.md:234` — no `.py`, `.ts` or `.sql` refers to it, and
  `audio_tools` has no database access at all (narration caches on disk). It was
  created by hand from the spec and never used. Adding it to `001_schema.sql`
  would mean shipping a table nothing reads, so the decision is to **delete it
  from dev** instead, which is why dev shows 6 tables and a fresh database shows
  5. If narration ever gets a database-backed cache, this is the table to revive
  — write the migration then.
- **The `p7-*` dev users.** `p7-free@example.com` and its two
  siblings exist in the development database only. **Production seeds no
  users and no admin**, by construction and proven empirically (a database
  migrated and never registered against has `users=0`), so this is housekeeping
  in dev rather than exposure in production.

### Security

- **Nothing scans the dependencies.** ECR basic scanning compares installed **OS
  packages** against the Clair database for the base image's distribution and
  stops there — it never reads `requirements.txt` or `package-lock.json`. So a
  completely clean report would say the base images are current while telling us
  nothing about `fastapi`, `langgraph`, `a2a-sdk` or `next`. Add `pip-audit`
  across the ten Python requirements files and `npm audit`, or `osv-scanner`,
  which covers both ecosystems in one pass and avoids ten invocations. Phase 10
  produced the first evidence that this is worth doing: `pip-audit` against the
  gateway's old pins found **36 known vulnerabilities in 2 packages**, neither
  of which ECR had ever reported, and its only remaining finding is `pip`
  itself from the base image. **Decide the gate separately from the report**: a scanner that fails the build on a
  transitive advisory with no fix available blocks deploys for something nobody
  can act on. The likely shape is report-always, fail only on a CRITICAL with a
  fix.
- **Rebuild Prometheus onto a distroless base.** A multi-stage image copying the
  static Go binary deletes all six remaining busybox findings at once, and every
  future one, because there would be no shell, no coreutils and no package
  manager in the image at all. `prom/prometheus` ships a **full busybox** purely
  so the image has a shell, and Prometheus invokes none of it;
  `/bin/prometheus` and `/bin/promtool` are real Go binaries, so the copy is two
  files plus `prometheus.yml`. **Checked first, as it should be: there is no
  healthcheck** — neither the compose file nor the upstream image declares one,
  and nothing depends on Prometheus being healthy — so the move breaks nothing
  today. It does close the door on the *easy* version of one: the obvious
  `wget -qO- localhost:9090/-/healthy` works only because busybox provides
  `wget`. If a healthcheck is ever wanted, add it **before** the distroless move,
  as an exec-form probe needing no shell. The cost is owning a build we get
  upstream today.
- **A minimal Python base, to drop `perl-base` and `util-linux`.** Those two
  packages are the entire remaining Debian finding set, and nothing invokes
  either: the services run `uvicorn` / `python main.py` and never shell out.
  Distroless `python3`, or a slim build with the packages removed, would delete
  twenty of the twenty-one remaining criticals in one change across ten images.
  **Measure before committing**: distroless Python pins its own CPython patch
  version independently of the `python:` tags, has no shell (so
  `docker compose exec … sh` stops working, which every spend-cap and guard proof
  in this project has leaned on), and `pip install` must move to a builder
  stage. The ten Dockerfiles are near-identical so the change is mechanical —
  but `check_fake_guards.sh` boots every image and is the thing that has to keep
  passing.
- **A Redis JWT denylist, for instant logout and instant demotion.** `tier` and
  `sub` are claims in the token and `get_current_user` reads them from the token
  on every request, never from the database — so a logout leaves a valid
  credential in the wild until it expires, and a tier change (see *Promoting an
  admin*) does not take effect until the user signs in again. A denylist keyed
  by `jti` in Redis fixes both directions. Note what it would cost: the gateway's
  auth path currently touches no store at all, and `services/locks.py` fails
  **open** precisely because Redis is allowed to be absent. An auth check that
  failed open would be a bypass, and one that failed closed would make Redis a
  hard dependency of signing in.

### Cost and model behaviour

- **Replace the cost estimates with measured data.** `.env.example`'s budget
  table rests on **one** measured turn plus a ~280-tokens-of-context-per-turn
  assumption, and its own sensitivity table shows 50 turns/day landing anywhere
  between 93% and 143% of the $0.50 target depending on that one number. After a
  week of real use, read `sf2_llm_cost_usd_total` out of Grafana — broken down by
  `tool`, which includes `plan_lore_search` — and replace the estimated rows. The
  caps make overspend bounded meanwhile, so this is measurement, not risk.
- **The lore planner never chooses to stop.** In the one measured real turn it
  used all three of `MAX_ROUNDS`, issuing three searches; the loop ended because
  the cap ran out, not because the model said it had enough. Its prompt tokens
  (3591) are nearly 3× `generate_story`'s, since each round carries the
  accumulated results. Consider `MAX_ROUNDS = 2`: roughly 4% off every turn, and
  on that evidence round 3 added little.
- **The planner's queries come out conversational, not as search terms** —
  *"Can you provide more details about the Neon Market and its role in cybernetic
  black markets?"* rather than a noun phrase. Structured output appears to make
  the model chattier than tool-call arguments did. Retrieval still worked (2
  chunks) and embedding search tolerates verbosity, but terse queries usually
  retrieve better. Prompt tuning in `plan_lore_search`.
- **Token-level streaming through A2A.** Story text is generated inside an MCP
  tool behind an A2A agent, so it arrives **whole** when the narrative node
  finishes; the 60 chars/s paced reveal is what makes it read as a stream, and
  that limit is documented rather than faked. Real token streaming needs A2A
  `message/stream` plus MCP progress notifications, end to end.

### Code quality

- **Four agents still stringify MCP content into their error messages.**
  `agents/narrative_director/agent.py` (×3: `search_lore`, `plan_lore_search`,
  `generate_story`), `agents/ending_evaluator/agent.py` and
  `agents/character_director/agent.py` all raise
  `RuntimeError(f"... failed: {r.content}")`, which interpolates a list of
  content parts and yields
  `[TextContent(type='text', text='…', annotations=None)]`. The gateway's
  `unwrap()` was fixed in step 2 (`gateway/services/mcp_client.py`'s
  `error_text()`); these were left because nothing parses them — they are
  logged, and `narrative_director`'s are swallowed by the best-effort planning
  `try/except`. One line each, but they have no shared helper, so fixing them
  means either four copies of `error_text()` or a shared module across four build
  contexts.

### Product

- **A dark "candlelight" theme.** The palette in `globals.css` is aged rag paper
  on purpose, and a dark variant is a second set of contrast numbers to measure,
  not a `prefers-color-scheme` block.

**Not on the backlog, and deliberately so:** "restore the spec's story
constants". `SEGMENT_WORDS` 60–90, delta 12–25 and `ENDING_WORDS` 120–180 are the
shipped values, not loosened test values. At the 60 chars/s reveal a 150–200-word
segment takes ~17s to finish appearing and a 300–400-word ending ~35s, and at a
delta of 5–15 a free 10-turn story almost always ends on `turn_limit` before
reaching progress 100. The full reasoning is beside the constants in
`mcp_servers/story_tools/main.py`. Changing them is a product decision about
pacing, not a cleanup.
