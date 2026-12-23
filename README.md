# WhimsyWrite

A multi-agent AI storytelling app: you pick a genre, and four agents build an
interactive story around your choices, one turn at a time.

**Live: https://whimsywrite.hpnejatian.com**

![A story page: the title "Signal in the Sump", a drop-capped opening paragraph in
a serif face on aged-paper stock, then the reader's choice in italic followed by
the next segment.](docs/images/story-page.png)

*A story page. The prose is real model output from a development run — not the
live site, and not canned test text. The reader's own choices are the italic
lines between the segments.*

---

## 1. What happens when a reader makes a choice

One turn, end to end:

1. The browser `POST`s the choice to `/api/games/{id}/turn/stream` and reads the
   reply as a stream of server-sent events.
2. The gateway checks the turn is the next one, takes a Redis lock on the game,
   and reserves one unit of the daily spend cap. A repeat of the turn the reader
   just played is served from Postgres instead, at no cost.
3. A LangGraph graph runs five nodes. Four of them are separate services reached
   over A2A; each one calls MCP tool servers, and the tool servers are the only
   things that talk to OpenAI and Pinecone.

   ```
   world_builder → narrative_director → ending_evaluator → commit ⇢ character_director
   ```

   `world_builder` retrieves lore for the scene, `narrative_director` writes the
   segment and three choices, `ending_evaluator` decides whether the story is
   over, `commit` writes the turn, and `character_director` updates the cast
   afterwards — after the commit, because the reader should not wait for it.
4. Stage events go back as they happen, so the page can say *consulting the
   lore…* while it waits. The story text arrives whole when the narrative node
   finishes and is revealed at 60 characters a second, which is what makes it
   read as a stream. See §10 — it is paced, not token-streamed, and that is
   stated rather than hidden.
5. The turn is committed in one transaction. If the reader closed the tab
   halfway through, the turn still finishes: the graph runs as a background task
   feeding a queue, so a turn that has already been paid for is never thrown
   away.

## 2. Architecture

```mermaid
flowchart TD
    B[Browser]
    B -->|HTTPS| CADDY[Caddy<br/>TLS, Let's Encrypt]
    CADDY --> WEB[Next.js 16<br/>pages + /api rewrite]
    WEB -->|same-origin, no CORS| API[FastAPI gateway<br/>auth · locks · spend caps · metrics]
    API --> LG[LangGraph orchestrator]

    LG -->|A2A| WB[world_builder]
    LG -->|A2A| ND[narrative_director]
    LG -->|A2A| EE[ending_evaluator]
    LG -->|A2A| CD[character_director]

    WB -->|MCP| KT[knowledge-tools]
    ND -->|MCP| KT
    ND -->|MCP| ST[story-tools]
    EE -->|MCP| ST
    CD -->|MCP| CT[character-tools]
    API -->|MCP| AT[audio-tools]

    KT --> OAI[OpenAI]
    ST --> OAI
    AT --> OAI
    KT --> PC[(Pinecone)]

    API --> PG[(Postgres)]
    CT --> PG
    API --> RD[(Redis<br/>turn locks · spend caps)]

    PROM[Prometheus] -. scrapes .-> API
    PROM -. scrapes .-> ST
    PROM -. scrapes .-> KT
    PROM -. scrapes .-> AT
    GRAF[Grafana] --> PROM
    API -->|admin-only proxy| GRAF
```

Sixteen containers on one host: fourteen images this repository builds, plus
upstream `postgres` and `redis`. Grafana publishes no port of its own — the only
way to it is a gateway route behind an admin-tier check.

## 3. Engineering decisions worth arguing about

**Tier filtering happens inside the vector query, not after it.** `search_lore`
passes `filter={"tier_required": {"$in": allowed_tiers}}` to Pinecone, so
premium lore is never in the result set a free reader's model sees. Filtering
afterwards would be simpler and would work — until the day someone logs the
unfiltered list, or returns it in an error, or the filter is applied one branch
too late. The trade-off is real: the filter costs recall, because a
tier-restricted chunk that would have been the best match is simply absent
rather than replaced. For lore that is the right way round.

**The turn lock fails OPEN; the spend caps fail CLOSED.** Both use Redis, and
they disagree on purpose. If Redis is unreachable the lock is skipped and the
turn proceeds: losing the lock costs one duplicate turn, and Postgres'
`UNIQUE (game_id, turn_number)` still owns correctness, so refusing every reader
to save a few cents would be the wrong trade. If Redis is unreachable the spend
cap *refuses*: losing the counter means no limit at all, and an unbounded bill
is not recoverable the way a duplicate turn is. Both directions are tested with
Redis actually stopped.

**Every OpenAI call lives in an MCP tool server, and a checker enforces it.**
One layer holds the API key, the `FAKE_LLM` switch and the cost metric together,
so "measured" and "fakeable" are properties of *where a call is* rather than of
whether anyone remembered. `check_deploy_compose.py` asserts that only
`story-tools`, `knowledge-tools` and `audio-tools` are given `OPENAI_API_KEY`.
This rule was added after a planner inside an agent spent real money that no
metric could see — the end-to-end suite was buying completions while reporting
that it had spent nothing.

**Turns are idempotent.** A turn is identified by `(game_id, turn_number)`, so
re-sending the latest turn with the same choice replays it from Postgres instead
of generating it again. A stale `turn_number` gets a 409 carrying the real count
so the client can resync; a duplicate still in flight gets the same shape from
the Redis lock. The cost of that design is that the client must track
`turn_number` and handle two kinds of 409; the benefit is that a double-click, a
flaky connection and a second browser tab all cost nothing.

## 4. A2A and MCP are more than an app this size needs

That is true, and it is the reason they are here.

Four agents behind an A2A protocol and four MCP servers is a lot of moving parts
for one game. A single process with four functions would serve readers equally
well and would be easier to run. What the split buys is the thing this project
is for: each agent is independently deployable, independently scalable and
independently *observable*, and the boundaries are real network calls rather
than imports, so "best-effort dependency" and "essential dependency" are
enforced rather than documented. The invariant in §3 about where OpenAI calls
live only exists because there is a layer for it to be true of.

It also costs something honest: a turn crosses eight process boundaries, and a
missing environment variable in any of them is a container that will not start.
That is why ten services declare `${APP_ENV:?}` and why the guards are tested by
booting every image.

## 5. Production

One `t3.small` in `us-east-1` running everything under Docker Compose, with
Caddy terminating TLS and Postgres and Redis as containers beside the
application.

| | this | the managed design |
|---|---|---|
| compute | one t3.small under Compose | Elastic Beanstalk |
| database | `postgres` container on an encrypted gp3 volume | RDS |
| cache / locks | `redis` container | ElastiCache |
| TLS | Caddy, Let's Encrypt | ALB + ACM |
| **cost** | **~$21/month** | **~$70/month** |

The managed design is a documented scale-up path rather than a rejected one, and
one decision keeps it a swap instead of a rewrite: the application takes a single
`DATABASE_URL`, not five `POSTGRES_*` parts, because RDS needs `?sslmode=require`
and parts cannot express it.

What the single host genuinely costs is redundancy. Hardware failure under the
instance is covered by a CloudWatch alarm with the `recover` action, which keeps
the instance id and the Elastic IP so DNS never changes. A failure *inside* the
guest is not, and deliberately is not — `recover` fixes none of those and would
reboot in a loop. The answer to losing the host is the nightly backup and a
relaunch, which is why the restore drill is run rather than assumed.

**What would trigger the move:** a second environment (at which point the
question stops being "is this policy correct" and becomes "are these two the
same"), or any requirement that the site survive the loss of one machine.
Traffic alone would not — a t3.small is nowhere near its limit.

## 6. Security

- **GitHub Actions authenticates by OIDC. There is no AWS key stored anywhere.**
  The only configuration in GitHub is a role ARN, which is an identifier rather
  than a secret. Two roles: one for pushing images, trusted only for the branch
  ref; one for deploying, trusted only for `environment:production`, which a job
  presents *instead of* the branch ref. So a push cannot assume the deploy role,
  and the manual approval is not a setting the workflow could edit around.
- **No SSH, and no port 22 in the security group.** Administration is
  `aws ssm start-session`: the agent dials out, access is an IAM decision rather
  than an `authorized_keys` file, and every session is logged against a named
  principal.
- **Containers cannot reach the instance role.** IMDS is launched with
  `HttpTokens=required` and `HttpPutResponseHopLimit=1`, and a container's
  packets spend that one hop crossing the Docker bridge. This is measured on the
  host rather than assumed, by a script that prints only the *size* of any
  credential it fetches.
- **Secrets live in Parameter Store** and reach the host only as a mode-600
  `.env` written at deploy time. A rotation takes effect on the next release,
  which is a property to rely on rather than a gap.
- **Images are tagged only by commit SHA and ECR tags are immutable**, so a
  rollback is a tag change to a tag that still means what it meant. Every base
  image is pinned by digest and bumped by Dependabot.

[`SECURITY.md`](SECURITY.md) has the residual CVEs, the reachability argument
for each, the measured IMDS result, and the three things a scan cannot tell you.

## 7. Testing and monitoring

**The end-to-end suite is free and deterministic.** `npm run e2e` runs ten
Playwright tests in about twenty seconds against the real stack with only the
three MCP tool servers faked — A2A, LangGraph, Redis locks, Postgres, SSE,
cookies, metrics and the UI are all genuine. The fake sits behind three
independent guards, each of which fails closed: `FAKE_LLM` is honoured only when
`APP_ENV` is explicitly `development` or `test`, and a missing or misspelled
`APP_ENV` counts as production and refuses to start. A separate one-test project
spends about 1.4 cents against the real model to cover the one ending the faked
suite cannot reach.

**Nine Prometheus alerting rules**, delivered by a small script on the host
rather than by Alertmanager — Alertmanager would need AWS credentials, and the
IMDS hop limit above is exactly what keeps containers away from them. The relay
also watches four things no container can see: disk, memory, the backup, and
containers Prometheus does not scrape. Its own silence is covered by a
CloudWatch alarm on a heartbeat metric, because no alert can report that the
thing delivering alerts has stopped.

**The backups are judged on the artefact, not the exit code.** `pg_dump`'s
status is lost to the `| gzip`, so the script asserts the gzip decompresses, is
over 1000 bytes, and contains `CREATE TABLE` or `COPY` — which is what catches a
dump taken while the database container was down, a perfectly valid, perfectly
empty file. A restore drill restores the newest backup into a throwaway
container with no network, no published port and no volume, and asserts the
tables and row counts. It has been run against a real production backup.

## 8. Run it locally

Everything is containerized, including the web app.

```fish
cp .env.example .env            # APP_ENV=development is required; nothing starts without it
docker compose up -d            # 15 containers; migrate creates the schema and exits
docker compose logs --tail 5 api
```

Fifteen rather than production's sixteen: Caddy sits behind a profile, because
in development there is nothing to terminate TLS for. Then open
http://localhost:3002. For frontend work with hot reload, run the web
app on the host instead, on its own port so the container keeps 3002:

```fish
cd web; npm install; npm run dev -- -p 3001
```

The end-to-end suite needs the faked stack:

```fish
docker compose -f docker-compose.yml -f docker-compose.e2e.yml up -d
cd web; npm run e2e
```

To stop everything, including Postgres and Redis, which sit behind a profile:

```fish
COMPOSE_PROFILES=localdata docker compose down
```

`.env.example` documents every variable, including the reasoning behind each
spend cap. Lore lives in `lore/` and is embedded into Pinecone by
`scripts/embed_lore.py`; `--dry-run` prints every chunk and writes nothing.

## 9. Known limits, and what is next

- **Story text is not streamed token by token.** It is generated inside an MCP
  tool behind an A2A agent, so it arrives whole when the narrative node
  finishes; the 60 chars/s reveal is what makes it read as a stream. Real token
  streaming needs A2A `message/stream` plus MCP progress notifications, end to
  end.
- **Nothing scans the dependencies in CI.** ECR's scanning compares installed OS
  packages against the Clair database and never reads `requirements.txt` or
  `package-lock.json`. The right shape is `osv-scanner` across both ecosystems,
  reporting always and failing only on a critical with a fix available.
- **Smaller base images.** Ten of the fourteen images share `python:3.12-slim`,
  and its remaining findings are entirely `perl-base` and `util-linux` — two
  packages nothing here invokes. A distroless base would delete them in one
  change, at the cost of losing the shell that every guard proof in this project
  leans on.
- **The cost model rests on one measured turn.** A turn costs about half a cent,
  of which the lore planner is 11%, but the per-turn context estimate is an
  assumption. A week of `sf2_llm_cost_usd_total` broken down by tool would
  replace it with data. The caps make overspend bounded meanwhile, so this is
  measurement rather than risk.
- **No Terraform.** There are a handful of AWS resources, created once, and the
  thing that actually needs to be reviewable is *what the trust policy permits* —
  which reads better as twenty lines of JSON with a checker beside it than as
  HCL plus a state file. That calculus changes with a second environment.
- **A dark theme.** The palette is aged rag paper on purpose; a dark variant is a
  second set of contrast ratios to measure, not a `prefers-color-scheme` block.
