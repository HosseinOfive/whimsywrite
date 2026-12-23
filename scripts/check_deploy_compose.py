"""Refuse to ship a rendered production compose file that is wrong.

    python3 -I scripts/check_deploy_compose.py deploy/docker-compose.yml
    python3 -I scripts/check_deploy_compose.py --bundle deploy/docker-compose.yml \
        --against deploy/docker-compose.render.yml

--bundle adds the two rules that apply only AFTER CI substitutes ECR_REGISTRY
and IMAGE_TAG: every image we build is pinned to a full commit SHA, and nothing
else was substituted. It needs --against, the unsubstituted render the bundle
was made from, because "what did the substitution change" is a question only
those two files together can answer. The render itself must FAIL rule B1, which
is why these are a separate mode rather than two more rules.

Run with -I so nothing on the host's PYTHONPATH or user site dir can shadow an
import. No third-party dependency: the structure comes from
`docker compose config --format json` on THE RENDERED FILE ITSELF, which is the
artefact that gets zipped and uploaded -- not a fresh render that might differ
from what is on disk. --no-interpolate keeps every ${VAR} as a literal string,
which is exactly what the secret check needs to see.

Each rule below is here because getting it wrong is silent. A stray published
port, an APP_ENV that re-opens the dev allowlist, a secret baked in as a
literal: none of them stop the stack from coming up, and all of them are
findable only by looking.

Phase 9 step 3 moved production from Elastic Beanstalk behind an ALB, with RDS
and ElastiCache, to a single EC2 host running the whole stack under Compose.
Three rules INVERTED rather than relaxed: the one published port moved from
`web` to `caddy` (two of them, 80 and 443), and db and redis went from
"must not start" to "must start". The rules that did not change are the ones
that were never about the hosting shape -- APP_ENV, COOKIE_SECURE, no build:,
no literal secrets, the OpenAI key's three holders, Grafana off `edge`, and the
caps as bare references.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

# A secret must be a ${VAR} reference so Elastic Beanstalk supplies it at deploy
# time. A literal here means it is in a file, and the file is in a zip.
SECRET_RE = re.compile(r".*(_KEY|_SECRET|_PASSWORD)$")
SECRET_NAMES = {"DATABASE_URL", "REDIS_URL"}
VAR_REF_RE = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*(:?[-?][^}]*)?\}$")

# Services whose APP_ENV must be the literal string. Derived from the file, not
# hard-coded: anything that declares APP_ENV at all has to say production.
LITERAL_PROD = "production"


def load(path: Path) -> dict:
    out = subprocess.run(
        ["docker", "compose", "-f", str(path), "config",
         "--no-interpolate", "--format", "json"],
        capture_output=True, text=True,
    )
    if out.returncode != 0:
        sys.exit(f"could not parse {path}:\n{out.stderr.strip()}")
    return json.loads(out.stdout)


def env_of(svc: dict) -> dict[str, str]:
    """Compose renders `environment` as a list of KEY=VALUE; make it a dict."""
    raw = svc.get("environment") or []
    if isinstance(raw, dict):
        return {k: ("" if v is None else str(v)) for k, v in raw.items()}
    pairs = {}
    for item in raw:
        key, _, value = str(item).partition("=")
        pairs[key] = value
    return pairs


# The only services permitted an OpenAI key: the MCP tool servers, which are the
# layer where the fake and the cost metrics live. See rule 8.
OPENAI_KEY_HOLDERS = frozenset({"story-tools", "knowledge-tools", "audio-tools"})

# Which service enforces which daily spend cap. The gateway admits turns; only
# audio-tools can tell a paid TTS generation from a free cache hit. See rule 9.
CAP_VARS = {"api": "DAILY_TURN_CAP", "audio-tools": "DAILY_NARRATION_CAP"}

# The only service permitted a host port, and the only two ports it may use.
# Phase 9 step 3: one EC2 host, so the edge is a container rather than an ALB.
EDGE_SERVICE = "caddy"
EDGE_PORTS = frozenset({"80", "443"})

# Services that must START on a single host. db and redis were profiled off
# through step 2, when production meant RDS and ElastiCache; caddy is profiled
# off in the BASE file so development binds nothing to 80. All three have to be
# requested by the production override. See rule 5.
MUST_START = ("caddy", "db", "redis", "migrate")

# Which services must WAIT for the migration, and therefore cannot be started by
# a compose file that forgot it. See rule 13.
SCHEMA_DEPENDENTS = ("api", "character-tools")
MIGRATE_CONDITION = "service_completed_successfully"
PROJECT_NAME = "sf2"

# The restart policy every long-running service must carry, and the one the
# one-shot must not. See rule 15. `no` and the empty string are both how Compose
# renders "nothing was asked for", and they mean the same thing here.
RESTART_POLICY = "unless-stopped"
ONE_SHOT = "migrate"
NO_RESTART = frozenset({"no", ""})

# Persistent state, and which service owns it. Declaring the volume is half the
# property: a volume nobody mounts is a volume that is not keeping anything.
# See rule 12.
STATE_VOLUMES = {"postgres_data": "db", "redis_data": "redis", "caddy_data": "caddy"}

# Which services must receive which connection string, and from which service's
# point of view. On a single host these point at the db and redis containers; on
# the managed scale-up path they point at RDS and ElastiCache. The code cannot
# tell, which is the whole reason step 1 chose one DSN over five POSTGRES_*
# parts -- but the value must still arrive from the instance's env file rather
# than be frozen into an artefact. See rule 10.
DSN_VARS = {
    "api": ("DATABASE_URL", "REDIS_URL"),
    "character-tools": ("DATABASE_URL",),
    "audio-tools": ("REDIS_URL",),
}


# ── bundle mode ──────────────────────────────────────────────────────────────
# The artefact CI uploads is the rendered file with EXACTLY TWO variables
# substituted. Everything else must still be a ${VAR} the instance's env file
# fills in at `up` time.
BUNDLE_SUBSTITUTED = frozenset({"ECR_REGISTRY", "IMAGE_TAG"})

# <account>.dkr.ecr.<region>.amazonaws.com/sf2-<svc>:<40 hex>. Deliberately
# strict about all three parts: a short SHA, a `latest`, or an unresolved
# ${IMAGE_TAG} each produce a bundle that either does not deploy or deploys
# something nobody can name afterwards.
BUNDLE_IMAGE_RE = re.compile(
    r"^[0-9]{12}\.dkr\.ecr\.[a-z0-9-]+\.amazonaws\.com/sf2-[a-z0-9-]+:[0-9a-f]{40}$"
)

# Credential shapes that would be unmistakable in a diff and invisible in a
# 400-line YAML file. Same patterns render_deploy_compose.sh greps for; checked
# again here because the bundle passes through envsubst after that script ran.
CREDENTIAL_RE = re.compile(r"(sk-[A-Za-z0-9_-]{20,}|pcsk_[A-Za-z0-9_-]{20,})")


def port_pair(spec) -> tuple[str, str]:
    """(published, target) from either rendering of a ports entry.

    With --no-interpolate a port whose published side is a ${VAR} stays a
    string; a fully literal one is already a mapping.
    """
    if isinstance(spec, dict):
        return str(spec.get("published")), str(spec.get("target"))
    published, _, target = str(spec).rpartition(":")
    return published, target


def check(path: Path) -> list[str]:
    doc = load(path)
    services: dict[str, dict] = doc.get("services") or {}
    fails: list[str] = []

    if not services:
        return [f"{path} declares no services at all"]

    # 1. `caddy` is the only service that publishes a port, and it publishes
    #    exactly 80 and 443, each to the same container port.
    #
    #    Through step 2 this rule named `web` on 80, because an ALB terminated
    #    TLS and forwarded plain HTTP to the instance. On a single host the
    #    terminator is a container we own, and web keeping a host port would be
    #    a second way in that skips TLS entirely -- reachable by anyone the
    #    security group lets through, with no certificate and no redirect.
    #
    #    "caddy publishes NOTHING" is as fatal as "something else publishes
    #    too", and it is the easier mistake to make: `ports: !reset` followed by
    #    a replacement list silently discards the list as well, which is exactly
    #    how web first rendered in step 1. A stack nobody can reach starts,
    #    passes its healthchecks and looks fine.
    publishing = {n: s["ports"] for n, s in services.items() if s.get("ports")}
    if set(publishing) != {EDGE_SERVICE}:
        detail = ""
        if EDGE_SERVICE not in publishing:
            detail = (f" -- {EDGE_SERVICE} publishes nothing, so the site would "
                      f"be unreachable")
        elif "web" in publishing:
            detail = (" -- web must publish nothing; caddy terminates TLS and "
                      "reaches it over `edge`")
        fails.append(
            f"expected only `{EDGE_SERVICE}` to publish ports, got "
            f"{sorted(publishing) or 'none'}{detail}"
        )
    if EDGE_SERVICE in publishing:
        published_ports = set()
        for spec in publishing[EDGE_SERVICE]:
            published, target = port_pair(spec)
            published_ports.add(published)
            if published != target:
                fails.append(
                    f"{EDGE_SERVICE} maps host {published} to container {target}; "
                    f"the ACME HTTP-01 challenge and the HTTPS redirect both "
                    f"assume the public port IS the container port"
                )
        if published_ports != set(EDGE_PORTS):
            fails.append(
                f"{EDGE_SERVICE} publishes {sorted(published_ports)}, expected "
                f"{sorted(EDGE_PORTS)} (80 for the HTTP-01 challenge and the "
                f"redirect, 443 for the site itself)"
            )

    # 2. No build: anywhere. The instance pulls from ECR; it never builds.
    for name, svc in sorted(services.items()):
        if "build" in svc:
            fails.append(f"{name} still has a build: key; production must pull from ECR")

    # 3. APP_ENV is the literal "production" wherever it appears.
    for name, svc in sorted(services.items()):
        env = env_of(svc)
        if "APP_ENV" not in env:
            continue
        if env["APP_ENV"] != LITERAL_PROD:
            fails.append(
                f"{name} has APP_ENV={env['APP_ENV']!r}, expected the literal "
                f"{LITERAL_PROD!r} (an interpolated value trusts the host to "
                f"announce itself, which is the bug this whole step exists for)"
            )

    # 4. COOKIE_SECURE is the literal "true" on api.
    api_env = env_of(services.get("api", {}))
    if api_env.get("COOKIE_SECURE") != "true":
        fails.append(
            f"api has COOKIE_SECURE={api_env.get('COOKIE_SECURE')!r}, expected \"true\""
        )

    # 5. caddy, db and redis MUST start under the default profile.
    #
    #    This rule is the inverse of what it said through step 2, and the
    #    inversion is the step. Then: "db and redis must NOT start -- in
    #    production they are RDS and ElastiCache, and a local Postgres would
    #    come up empty while the gateway happily used it." Now: they ARE the
    #    database and the cache, and caddy is the only thing that answers the
    #    internet. A service left behind a profile does not fail -- it is simply
    #    absent, and the stack comes up with the gateway unable to reach a
    #    database, or with nothing listening on 443 at all.
    for name in MUST_START:
        svc = services.get(name)
        if svc is None:
            fails.append(
                f"{name} is missing from the rendered file; on a single host it "
                f"is part of the stack, not a managed service elsewhere"
            )
            continue
        if svc.get("profiles"):
            fails.append(
                f"{name} is behind profile(s) {svc['profiles']}, so `docker "
                f"compose up` would not start it"
            )

    # 6. Every secret-looking variable is a ${VAR} reference, never a literal.
    for name, svc in sorted(services.items()):
        for key, value in sorted(env_of(svc).items()):
            if not (SECRET_RE.match(key) or key in SECRET_NAMES):
                continue
            if value == "":
                continue  # deliberately blanked (e.g. MAX_TURNS_FREE) is not a secret
            if not VAR_REF_RE.match(value):
                # Never print the value: this runs in CI logs.
                fails.append(
                    f"{name}.{key} is a literal value, not a ${{VAR}} reference "
                    f"({len(value)} characters)"
                )

    # 7. Grafana must not be on `edge`. It runs with anonymous Viewer access,
    #    which is safe ONLY because the sole route to it is the admin-gated
    #    proxy. On `edge` it would share a network with the public-facing web.
    graf_nets = set((services.get("grafana", {}).get("networks") or {}).keys())
    if "edge" in graf_nets:
        fails.append("grafana is attached to `edge`; it must be reachable only via api")

    # 8. Only the MCP tool servers hold an OpenAI key.
    #
    #    The invariant: every OpenAI call in this system lives in an MCP tool
    #    server, which is the one layer that holds the API key, the FAKE_LLM
    #    switch and the sf2_llm_cost_usd_total metric together. A call made
    #    anywhere else is unmeasured and unfakeable by construction -- exactly
    #    what narrative-director's lore planner was until Phase 9 step 2, when it
    #    spent real money on a suite advertised as free and no metric could see it.
    #
    #    Enforced here rather than left to a code comment because the failure is
    #    silent: adding the key back to an agent breaks nothing, costs money, and
    #    shows up in no dashboard. The next person to want an LLM call in an agent
    #    has to fail this check to get it, which is the conversation worth having.
    for name, svc in sorted(services.items()):
        if "OPENAI_API_KEY" in env_of(svc) and name not in OPENAI_KEY_HOLDERS:
            fails.append(
                f"{name} receives OPENAI_API_KEY; only {sorted(OPENAI_KEY_HOLDERS)} "
                f"may, so that every OpenAI call stays inside an MCP tool server"
            )

    # 9. The spend caps reach the services that enforce them, as ${VAR}
    #    references with NO default.
    #
    #    A default here would be bug J again: compose would substitute a
    #    permitted value before the container starts, so a host that never set
    #    the variable would run with whatever this file guessed instead of
    #    refusing. The caps' whole value is that they fail closed, and
    #    `${DAILY_TURN_CAP:-50}` in YAML would quietly take that away one layer
    #    above the Python that checks for it.
    for name, var in sorted(CAP_VARS.items()):
        svc = services.get(name)
        if svc is None:
            fails.append(f"{name} is missing, so {var} cannot be enforced")
            continue
        value = env_of(svc).get(var)
        if value is None:
            fails.append(f"{name} does not receive {var}; its spend cap would not be configured")
        elif value != "${" + var + "}":
            fails.append(
                f"{name}.{var} is {value!r}, not a bare ${{{var}}} reference; a "
                f"default or literal answers the fail-closed guard's question for it"
            )

    # 10. DATABASE_URL and REDIS_URL reach the services that need them, as bare
    #     ${VAR} references.
    #
    #     Rule 6 already refuses a LITERAL here, because both names are in
    #     SECRET_NAMES -- they carry a password. This rule is the other half:
    #     that they are PRESENT at all, and bare. On a single host it is
    #     tempting to write the dev value straight in, since `db` is right there
    #     and the password is "only" the container's; that would put a working
    #     credential into the artefact CI uploads, and would pin the stack to a
    #     local Postgres on the day it moves to RDS. Bare, so the instance's env
    #     file supplies it and the scale-up path stays a configuration change.
    for name, varnames in sorted(DSN_VARS.items()):
        svc = services.get(name)
        if svc is None:
            fails.append(f"{name} is missing, so {'/'.join(varnames)} cannot reach it")
            continue
        env = env_of(svc)
        for var in varnames:
            value = env.get(var)
            if value is None:
                fails.append(f"{name} does not receive {var}")
            elif value != "${" + var + "}":
                # Never print the value: rule 6's reasoning applies here too.
                fails.append(
                    f"{name}.{var} is not a bare ${{{var}}} reference "
                    f"({len(value)} characters)"
                )

    # 11. SITE_DOMAIN reaches caddy as a bare ${VAR} reference.
    #
    #     Not a secret -- a hostname is public by definition -- but a bare
    #     reference for the same reason APP_ENV is: a default would answer, on
    #     behalf of a host that never set its own domain, a question whose wrong
    #     answer is somebody else's hostname. Empty makes the entrypoint refuse
    #     to start by name (infra/caddy/entrypoint.sh), which is the outcome we
    #     want; a `${SITE_DOMAIN:-localhost}` here would instead bring the site
    #     up on an internal-CA certificate that every browser rejects, which
    #     looks like a TLS bug rather than a missing variable.
    caddy_env = env_of(services.get(EDGE_SERVICE, {}))
    if caddy_env.get("SITE_DOMAIN") != "${SITE_DOMAIN}":
        fails.append(
            f"{EDGE_SERVICE}.SITE_DOMAIN is {caddy_env.get('SITE_DOMAIN')!r}, not "
            f"a bare ${{SITE_DOMAIN}} reference"
        )

    # 12. The state volumes are declared AND mounted by the service that owns
    #     them.
    #
    #     Declaring one is only half the property: a volume nobody mounts keeps
    #     nothing. Each of these loses something different and silently. Postgres
    #     loses every game. Redis loses the day's spend counters, which resets
    #     the caps mid-day rather than breaking anything visible. caddy_data
    #     loses the ACME account key and the certificates, and Let's Encrypt
    #     rate-limits duplicate certificates to five per week -- so the cost of
    #     that one is not felt on the deploy that drops it, but on the sixth
    #     deploy of the week, when the site simply has no certificate.
    declared = set((doc.get("volumes") or {}).keys())
    for volume, owner in sorted(STATE_VOLUMES.items()):
        if volume not in declared:
            fails.append(f"named volume {volume} is not declared")
        svc = services.get(owner)
        mounts = {m.get("source") for m in (svc or {}).get("volumes") or []
                  if isinstance(m, dict)}
        if svc is not None and volume not in mounts:
            fails.append(
                f"{owner} does not mount {volume}, so its state would live in "
                f"the container's writable layer and vanish with it"
            )

    # 13. The services that read the schema WAIT for the migration.
    #
    #     Rule 5 already asserts `migrate` is in the file and starts by default.
    #     This is the other half, and it is the half that failed: a migrate
    #     service nobody depends on runs in parallel with the gateway, and the
    #     gateway's first request still arrives before `users` exists. The
    #     symptom is the one Phase 9 step 3's first CI run produced -- every
    #     registration 500s with `relation "users" does not exist` while every
    #     container reports healthy.
    #
    #     The condition must be service_completed_successfully, not
    #     service_started: a migration that STARTED proves nothing, and a
    #     migration that FAILED must stop the stack coming up rather than let it
    #     come up broken.
    for name in SCHEMA_DEPENDENTS:
        svc = services.get(name)
        if svc is None:
            fails.append(f"{name} is missing from the rendered file")
            continue
        dep = (svc.get("depends_on") or {}).get("migrate")
        if dep is None:
            fails.append(
                f"{name} does not depend on `migrate`, so it can start before "
                f"the schema exists -- every request touching the database "
                f"would 500 while the container reports healthy"
            )
        elif dep.get("condition") != MIGRATE_CONDITION:
            fails.append(
                f"{name} depends on `migrate` with condition "
                f"{dep.get('condition')!r}, expected {MIGRATE_CONDITION!r}; a "
                f"migration that merely started proves nothing, and one that "
                f"failed must stop the stack rather than let it come up broken"
            )
        elif dep.get("required") is False:
            fails.append(
                f"{name}'s dependency on `migrate` is required: false, so a "
                f"missing migrate service would be silently skipped"
            )


    # 14. The project name is pinned to `sf2`.
    #
    #     Compose takes the project name from the directory it runs in, and
    #     deploy.sh runs from /opt/sf2/releases/<sha>/. Without a pinned name
    #     every release is its own project: `abc123` with volume
    #     `abc123_postgres_data`, then `def456` with an EMPTY
    #     `def456_postgres_data` beside it. The database looks wiped by the
    #     deploy, the real data is still on the disk under the previous
    #     release's name, and `docker compose down` from the new directory
    #     cannot even see the old containers to stop them -- so the two stacks
    #     race for port 443 and the old one keeps serving.
    #
    #     This is asserted on the RENDERED file rather than trusted to the
    #     override, because it is the merged document the instance runs and a
    #     `name:` in the wrong file is invisible here: the base file must NOT
    #     carry it (development's project is already sf2_prototype, with six
    #     volumes under that prefix), so "it is in a compose file somewhere" is
    #     not the property worth checking.
    if doc.get("name") != PROJECT_NAME:
        fails.append(
            f"the project name is {doc.get('name')!r}, expected "
            f"{PROJECT_NAME!r}; without it Compose names the project after "
            f"/opt/sf2/releases/<sha>, so every deploy would start a second "
            f"stack with its own empty volumes instead of replacing the first"
        )

    # 15. Every long-running service restarts; the one-shot does not.
    #
    #     Through Phase 9 NOTHING in either compose file carried a restart
    #     policy, so Docker's default of `no` applied everywhere. A container
    #     that exited stayed exited, and nothing brought the site back after a
    #     reboot -- including the one reboot this host is designed to have, the
    #     StatusCheckFailed_System alarm's `recover` action, which is the exact
    #     moment the stack is most expected to come back on its own.
    #
    #     Asserted here rather than trusted to the override for the usual
    #     reason: this is the merged document the instance runs, and the base
    #     file deliberately carries no policy (in development a crashed
    #     container should stay crashed, where a developer can see it).
    #
    #     `migrate` is the exception and is asserted in the other direction. A
    #     restart policy on a container that is SUPPOSED to exit turns a
    #     successful migration into a crash loop, and because `migrate` exits 0
    #     the loop would look like success being repeated rather than a fault.
    for name, svc in sorted(services.items()):
        policy = str(svc.get("restart") or "")
        if name == ONE_SHOT:
            if policy not in NO_RESTART:
                fails.append(
                    f"{name} has restart: {policy!r}. It is a one-shot that "
                    f"exits 0 when it succeeds, so a restart policy turns a "
                    f"successful migration into a loop that keeps re-running it"
                )
        elif policy != RESTART_POLICY:
            fails.append(
                f"{name} has restart: {policy!r}, expected {RESTART_POLICY!r}; "
                f"without it a reboot -- including the recover action's -- "
                f"leaves the container stopped and nothing brings it back"
            )
    return fails


def check_bundle(path: Path, reference: Path, root: Path) -> list[str]:
    """The two rules that apply only to the substituted deploy bundle.

    `reference` is the UNSUBSTITUTED render the bundle was made from. Both are
    needed, and the first attempt at rule B2 shows why: compared against the
    compose SOURCES, four variables look like they were substituted when they
    were never in the render to begin with -- APP_ENV and MAX_TURNS_FREE are
    replaced by literals in docker-compose.prod.yml, GRAFANA_ROOT_URL is
    overridden, and WEB_HOST_PORT belongs to a ports list production resets.
    The precise question is not "which variables does the repository mention"
    but "what did the substitution change", and only the render can answer it.

    Not folded into check(): the render must FAIL rule B1, since its images are
    still ${ECR_REGISTRY}/...:${IMAGE_TAG}, and the render is a legitimate
    artefact in its own right -- it is what the local rehearsal uses.
    """
    doc = load(path)
    services: dict[str, dict] = doc.get("services") or {}
    raw = path.read_text()
    fails: list[str] = []

    if not reference.is_file():
        return [f"no reference render at {reference}; rule B2 cannot run without it"]

    # Which services production pulls from OUR registry, as docker-compose.prod.yml
    # declares them. The rest (db, redis) run pinned upstream images and are held
    # to a different, weaker standard: an explicit tag that is not `latest`.
    prod = root / "docker-compose.prod.yml"
    ours = set(re.findall(r"\$\{ECR_REGISTRY\}/([a-z0-9-]+):", prod.read_text()))

    # B1. Every image we build is pinned to a full commit SHA in our registry.
    #
    #     "The tag is the commit" is the claim the whole pipeline rests on:
    #     rollback is a tag change, and what runs is what CI tested. A `latest`
    #     breaks both -- the instance would pull whatever was pushed last, which
    #     is not necessarily what this bundle was built from. An unresolved
    #     ${IMAGE_TAG} is worse: compose would resolve it from the instance's
    #     own env file, so the bundle would not say what runs.
    for name, svc in sorted(services.items()):
        image = str(svc.get("image") or "")
        if not image:
            fails.append(f"{name} has no image: in the bundle")
            continue

        if f"sf2-{name}" in ours:
            if BUNDLE_IMAGE_RE.match(image):
                continue
            why = "is not <registry>/sf2-<svc>:<40-hex commit sha>"
            if "${" in image:
                why = ("still contains an unsubstituted variable; the instance "
                       "would resolve it from its own env file, so the bundle "
                       "would not say what runs")
            elif image.endswith(":latest"):
                why = ("is tagged latest; rollback is a tag change and `latest` "
                       "is not a tag you can roll back to")
            fails.append(f"{name}.image {image!r} {why}")
        else:
            # Upstream (postgres, redis). Not ours to tag by SHA, but it must
            # still be a specific version: `postgres:latest` would move under a
            # running stack on the next pull, and a major version change there
            # is a data migration nobody asked for.
            tag = image.rpartition(":")[2] if ":" in image.rpartition("/")[2] else ""
            if not tag or tag == "latest":
                fails.append(
                    f"{name}.image {image!r} is an upstream image with no "
                    f"specific version; it would move under a running stack"
                )

    # B2. The substitution touched ECR_REGISTRY and IMAGE_TAG and NOTHING else.
    #
    #     This is the real content of "no secret value appears in the file". A
    #     bare `envsubst` substitutes EVERY variable it finds from the
    #     environment -- and that environment holds whatever the workflow put
    #     there. The symptom is not an error: it is a perfectly valid compose
    #     file with the secrets written out, uploaded as a build artefact that
    #     anyone with read access to the run can download.
    #
    #     Checked as absence-of-reference, never as presence-of-secret, because
    #     a secret's VALUE is precisely what this script must never be given.
    #     If ${JWT_SECRET} is no longer a reference, something replaced it, and
    #     nothing in this pipeline legitimately could.
    before = set(VAR_IN_COMPOSE_RE.findall(reference.read_text()))
    after = set(VAR_IN_COMPOSE_RE.findall(raw))

    for var in sorted(before - after - BUNDLE_SUBSTITUTED):
        fails.append(
            f"${{{var}}} was a reference in the render and is not in the bundle; "
            f"only {sorted(BUNDLE_SUBSTITUTED)} may be substituted, so something "
            f"wrote a value in -- check the envsubst allowlist"
        )
    for var in sorted(after & BUNDLE_SUBSTITUTED):
        fails.append(
            f"${{{var}}} was NOT substituted; images are meant to be pinned in "
            f"the bundle, not resolved on the instance"
        )
    for var in sorted(after - before):
        fails.append(f"${{{var}}} appears in the bundle but not in the render")

    if CREDENTIAL_RE.search(raw):
        # Never print the match.
        fails.append("the bundle contains something shaped like a live API key")

    return fails


COMPOSE_FILES = ("docker-compose.yml", "docker-compose.prod.yml")
VAR_IN_COMPOSE_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)")


def check_env_example(root: Path) -> list[str]:
    """Every ${VAR} either compose file uses must appear in .env.example.

    Separate from the rendered-file checks because it is about the repo, not the
    artefact: a variable nobody documented is one a deployer cannot know to set,
    and the failure shows up as a service refusing to start on the instance --
    which is the right behaviour, found at the worst possible time.
    """
    example = root / ".env.example"
    if not example.is_file():
        return [".env.example is missing"]

    # A commented-out `# WEB_HOST_PORT=3002` still documents the variable; what
    # matters is that a reader can find it, not that it has a value.
    documented = {
        m.group(1)
        for line in example.read_text().splitlines()
        if (m := re.match(r"^\s*#?\s*([A-Z][A-Z0-9_]*)=", line))
    }

    used: set[str] = set()
    for name in COMPOSE_FILES:
        path = root / name
        if path.is_file():
            used |= set(VAR_IN_COMPOSE_RE.findall(path.read_text()))

    missing = sorted(used - documented)
    return [
        f".env.example does not document {v}, which the compose files reference"
        for v in missing
    ]


def main() -> int:
    argv = sys.argv[1:]
    bundle = "--bundle" in argv
    reference = None
    if "--against" in argv:
        i = argv.index("--against")
        try:
            reference = Path(argv[i + 1])
        except IndexError:
            print("--against needs the path of the unsubstituted render")
            return 2
        argv = argv[:i] + argv[i + 2:]
    args = [a for a in argv if a != "--bundle"]
    if len(args) != 1 or (bundle and reference is None):
        print(__doc__)
        return 2
    path = Path(args[0])
    if not path.is_file():
        sys.exit(f"no such file: {path}")

    root = Path(__file__).resolve().parent.parent
    fails = check(path)
    fails += check_env_example(root)
    if bundle:
        assert reference is not None
        fails += check_bundle(path, reference, root)
    if fails:
        print(f"\n  {path}: {len(fails)} problem(s)\n")
        for f in fails:
            print(f"  FAIL  {f}")
        print()
        return 1
    mode = "bundle" if bundle else "render"
    print(f"  {path}: all checks passed ({mode})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
