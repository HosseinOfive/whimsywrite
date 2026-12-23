# WhimsyWrite 2.0 (sf2_prototype): guide for Claude Code

A distributed multi-agent AI storytelling app, built as a portfolio project. Its purpose is to demonstrate senior-level engineering judgment, so **every change should be explainable**. When you make a decision, say why, including when something is a trade-off or deliberately over-engineered.

## Branches: `main` is the reference implementation, `deploy/aws-ec2` is production

Since Phase 9 step 3 the repository has two long-lived branches, and the split is
deliberate rather than a workflow habit.

- **`main` is finished.** It is the reference implementation — the thing a reader
  is pointed at to see the architecture. It does not change for deployment
  reasons.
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
# db and redis are behind the `localdata` profile (COMPOSE_PROFILES=localdata in
# .env), because production uses RDS and ElastiCache.
COMPOSE_PROFILES=localdata docker compose down   # plain `down` leaves db+redis UP

# frontend (host, for HMR). The CONTAINER serves 3002; 3001 stays free for this.
cd web; npm run dev -- -p 3001            # http://localhost:3001
npm run api:types                         # regenerate src/lib/api/schema.d.ts from the gateway's OpenAPI
npm run build; and npm run start -- -p 3001   # production check (gzip active: SSE must still stream)

# production shape, rendered and asserted (no AWS involved)
./scripts/render_deploy_compose.sh        # -> deploy/ (gitignored), then checks it
python3 -I scripts/check_deploy_compose.py deploy/docker-compose.yml
./scripts/check_fake_guards.sh            # every fail-closed guard, 49 cases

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
npm run e2e        # 6 tests, ~45s, free. Needs: docker compose -f docker-compose.yml -f docker-compose.e2e.yml up -d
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
- **Compose must not answer the guard's question for it.** `${APP_ENV:-development}` was bug J in YAML: it substituted a *permitted* value before the container started, so a host that never set `APP_ENV` disarmed every guard. All nine Python services now use `${APP_ENV:?...}`. **Never reintroduce `:-` here.** The old `check_fake_guards.sh` could not see this because every case ran `docker run`, which bypasses Compose entirely; there is now a section that goes **through Compose** with an `--env-file` lacking `APP_ENV`.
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

## Out of scope for Phase 8 (Phase 9 or the backlog)
AWS deploy at games.hossein.ca, alerting rules, deleting the `p7-*` users, a dark "candlelight" theme, token-level streaming through A2A, and a Redis JWT denylist for instant logout. (Phase 9 step 1 did the published ports and `.env.example`.)

**On the backlog, from Phase 9 step 2.** None was changed in that step, deliberately: the first two are tuning, which does not belong in a structural commit, and the last two are follow-ups the step's own findings opened.

- **The lore planner never chooses to stop.** In the one measured real turn it used all three of `MAX_ROUNDS`, issuing three searches; the loop ended because the cap ran out, not because the model said it had enough. Its prompt tokens (3591) are nearly 3× `generate_story`'s, since each round carries the accumulated results. Consider `MAX_ROUNDS = 2`: roughly a 4% saving on every turn, and on that evidence round 3 added little.
- **The planner's queries come out conversational, not as search terms** — *"Can you provide more details about the Neon Market and its role in cybernetic black markets?"* rather than a noun phrase. Structured output seems to make the model chattier than tool-call arguments did. Retrieval still worked (2 chunks), and embedding search tolerates verbosity, but terse queries usually retrieve better. Prompt tuning in `plan_lore_search`.
- **Four agents still stringify MCP content into their error messages.** `agents/narrative_director/agent.py` (×3: `search_lore`, `plan_lore_search`, `generate_story`), `agents/ending_evaluator/agent.py` and `agents/character_director/agent.py` all raise `RuntimeError(f"... failed: {r.content}")`, which interpolates a list of content parts and yields `[TextContent(type='text', text='…', annotations=None)]`. The gateway's `unwrap()` was fixed in step 2 (`gateway/services/mcp_client.py`'s `error_text()`); these were left because nothing parses them — they are logged, and `narrative_director`'s are swallowed by the best-effort planning `try/except`. One line each, but they have no shared helper, so fixing them means either four copies of `error_text()` or a shared module across four build contexts.
- **Replace the cost estimates with measured data.** `.env.example`'s budget table rests on ONE measured turn plus a ~280-tokens-of-context-per-turn assumption; the sensitivity table there shows 50 turns/day landing anywhere between 93% and 143% of the $0.50 target depending on that one number. After a week of real use, read `sf2_llm_cost_usd_total` out of Grafana — broken down by `tool`, which now includes `plan_lore_search` — and replace the estimated rows with real per-turn figures. The caps make overspend bounded in the meantime, so this is measurement, not risk.

**Not on the backlog, and deliberately so:** "restore the spec's story constants". `SEGMENT_WORDS` 60–90, delta 12–25 and `ENDING_WORDS` 120–180 are the shipped values, not loosened test values. At the 60 chars/s reveal a 150–200-word segment takes ~17s to finish appearing and a 300–400-word ending ~35s, and at a delta of 5–15 a free 10-turn story almost always ends on `turn_limit` before reaching progress 100. The full reasoning is beside the constants in `mcp_servers/story_tools/main.py`. Changing them is a product decision about pacing, not a cleanup.
