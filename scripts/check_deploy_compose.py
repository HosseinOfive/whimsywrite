"""Refuse to ship a rendered production compose file that is wrong.

    python3 -I scripts/check_deploy_compose.py deploy/docker-compose.yml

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


def check(path: Path) -> list[str]:
    doc = load(path)
    services: dict[str, dict] = doc.get("services") or {}
    fails: list[str] = []

    if not services:
        return [f"{path} declares no services at all"]

    # 1. Exactly one service publishes a port, it is `web`, it targets 3000, and
    #    the host side defaults to 80.
    #
    #    "web publishes NOTHING" is as fatal as "something else publishes too",
    #    and it is the easier mistake to make: `ports: !reset` followed by a
    #    replacement list silently discards the list as well, which is exactly
    #    how this file first rendered. A stack nobody can reach starts, passes
    #    its healthchecks and looks fine.
    publishing = {n: s["ports"] for n, s in services.items() if s.get("ports")}
    if set(publishing) != {"web"}:
        missing = "web" not in publishing
        fails.append(
            f"expected only `web` to publish ports, got {sorted(publishing) or 'none'}"
            + (" -- web publishes nothing, so the site would be unreachable"
               if missing else "")
        )
    for spec in publishing.get("web", []):
        # With --no-interpolate a port whose published side is a ${VAR} stays a
        # string; a fully literal one is already a mapping.
        if isinstance(spec, dict):
            target, published = spec.get("target"), str(spec.get("published"))
        else:
            published, _, target = str(spec).rpartition(":")
        if str(target) != "3000":
            fails.append(f"web publishes to container port {target}, expected 3000")

        # The ALB forwards to 80 on the instance, so that must be the DEFAULT --
        # not merely what today's shell happens to hold. ${WEB_HOST_PORT:-80}
        # satisfies it; ${WEB_HOST_PORT} alone does not, because an unset
        # variable would publish nothing.
        default = published
        m = re.fullmatch(r"\$\{[A-Za-z_][A-Za-z0-9_]*:-([^}]*)\}", published)
        if m:
            default = m.group(1)
        elif published.startswith("${"):
            fails.append(
                f"web's published port {published} has no default; the ALB "
                f"targets 80 and an unset variable would publish nothing"
            )
            continue
        if default != "80":
            fails.append(
                f"web's published port defaults to {default!r}, expected \"80\" "
                f"(the ALB forwards to 80 on the instance)"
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

    # 5. db and redis must not start under the default profile. In production
    #    they are RDS and ElastiCache; a local Postgres here would come up empty
    #    and the gateway would happily use it.
    for name in ("db", "redis"):
        svc = services.get(name)
        if svc is None:
            continue  # removed entirely is also fine
        if not svc.get("profiles"):
            fails.append(f"{name} has no profile, so it starts by default")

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
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    path = Path(sys.argv[1])
    if not path.is_file():
        sys.exit(f"no such file: {path}")

    fails = check(path)
    fails += check_env_example(Path(__file__).resolve().parent.parent)
    if fails:
        print(f"\n  {path}: {len(fails)} problem(s)\n")
        for f in fails:
            print(f"  FAIL  {f}")
        print()
        return 1
    print(f"  {path}: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
