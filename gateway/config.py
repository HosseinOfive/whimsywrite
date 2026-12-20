"""Gateway configuration, resolved once at import time and fail-closed.

Two rules, both learned from Phase 8's bugs I and J:

1. The environment allowlist is {"development", "test"}. Every other APP_ENV
   value -- missing, empty, misspelled, "staging", "prod" -- counts as
   production. A guard keyed on `== "production"` trusts every host to announce
   itself, and the host that forgets to (Elastic Beanstalk, a fresh ECS task
   definition, an unfinished k8s manifest) is exactly the one at risk.

2. A dev default is a convenience for development, never a fallback for
   production. Outside the allowlist a required variable must be set, or the
   process refuses to start. `dev_secret_change_me` sitting in a public repo is
   an admin token anyone can sign; it must be impossible to deploy.

There is deliberately no load_dotenv() here. A .env reaching an image would
silently re-supply every dev default and defeat rule 2, so the file is excluded
from all nine build contexts (.dockerignore) AND never read by the runtime.
Host-side scripts that want .env load it explicitly themselves; see
scripts/seed_genres.py.
"""
import os

_DEV_ENVS = frozenset({"development", "test"})

# No default. An unset APP_ENV must not resolve to a permitted value -- that is
# bug J, and compose re-opened it one layer up with ${APP_ENV:-development}.
APP_ENV = os.getenv("APP_ENV", "")
IS_DEV = APP_ENV in _DEV_ENVS


def _env_label() -> str:
    return APP_ENV or "<unset>"


def required(name: str, dev_default: str, *, min_length: int = 0) -> str:
    """The variable, or `dev_default` under development/test. Otherwise refuse.

    Never interpolates the VALUE into the error: these are secrets, and a
    RuntimeError goes to the container logs, which are not a secret store.
    """
    value = os.getenv(name) or ""
    if not value:
        if IS_DEV:
            return dev_default
        raise RuntimeError(
            f"{name} is not set and APP_ENV={_env_label()} is not one of "
            f"{sorted(_DEV_ENVS)}; refusing to start."
        )
    if len(value) < min_length and not IS_DEV:
        raise RuntimeError(
            f"{name} is shorter than the required {min_length} characters "
            f"(APP_ENV={_env_label()}); refusing to start."
        )
    return value


def required_bool(name: str, *, dev_default: bool, prod_value: bool) -> bool:
    """Strictly `true` or `false`. In production it must be `prod_value`.

    Strict because the quiet failure is the dangerous one: COOKIE_SECURE=yes
    parsed by truthiness is True, parsed by `== "true"` is False, and the second
    reading ships the session cookie over plain HTTP. A value we cannot read is
    an error, not a guess.
    """
    raw = os.getenv(name)
    if raw is None or raw == "":
        if IS_DEV:
            return dev_default
        return prod_value
    if raw not in ("true", "false"):
        raise RuntimeError(
            f"{name}={raw!r} is not 'true' or 'false' (APP_ENV={_env_label()}); "
            f"refusing to start."
        )
    parsed = raw == "true"
    if not IS_DEV and parsed is not prod_value:
        raise RuntimeError(
            f"{name}={raw} is not permitted when APP_ENV={_env_label()} "
            f"(it must be {str(prod_value).lower()}); refusing to start."
        )
    return parsed


def required_int(name: str, *, dev_default: int, minimum: int = 1) -> int:
    """A positive integer, or `dev_default` under development/test. Otherwise refuse.

    Strict for the same reason required_bool is. These are spend caps, and every
    sloppy reading of a cap fails in the expensive direction: int("") raises,
    int("abc") raises, and a try/except that swallowed either would hand back a
    default -- i.e. a host with a typo in its cap would run UNCAPPED while
    reporting a cap. A value we cannot read is an error, not a guess.

    `minimum` is 1, not 0. A cap of 0 is not "no spending allowed", it is almost
    certainly someone meaning "unlimited", and guessing which they meant is the
    one thing this module must never do. If a deployment genuinely wants nothing
    served, it stops the service.
    """
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        if IS_DEV:
            return dev_default
        raise RuntimeError(
            f"{name} is not set and APP_ENV={_env_label()} is not one of "
            f"{sorted(_DEV_ENVS)}; refusing to start."
        )
    try:
        value = int(raw.strip())
    except ValueError:
        raise RuntimeError(
            f"{name}={raw!r} is not an integer (APP_ENV={_env_label()}); "
            f"refusing to start."
        ) from None
    if value < minimum:
        raise RuntimeError(
            f"{name}={value} is below the minimum of {minimum} "
            f"(APP_ENV={_env_label()}); a cap of 0 or less is refused rather "
            f"than read as 'unlimited'. Refusing to start."
        )
    return value


class Settings:
    # One DSN, not five parts. RDS needs ?sslmode=require in step 4, and parts
    # cannot express it. asyncpg 0.30 parses sslmode from the DSN and validates
    # it (a bad value raises ClientConfigurationError before any connection).
    DATABASE_URL = required(
        "DATABASE_URL",
        "postgresql://postgres:storyforge_dev_pw_2026@localhost:5432/storyforge",
    )

    JWT_EXPIRY_HOURS = int(os.getenv("JWT_EXPIRY_HOURS", "24"))
    # 32 chars is the floor for HS256: the secret IS the key, and a short one is
    # brute-forceable offline from any single token the holder already has.
    JWT_SECRET = required("JWT_SECRET", "dev_secret_change_me", min_length=32)

    # Required in production even though the turn lock fails OPEN at runtime by
    # design: the global daily turn cap (step 2) counts in Redis, and a spend
    # guard that fails open is not a guard. Config must be present; whether a
    # given call tolerates Redis being down stays a per-feature decision.
    REDIS_URL = required("REDIS_URL", "redis://localhost:6379/0")

    KNOWLEDGE_TOOLS_URL = os.getenv("KNOWLEDGE_TOOLS_URL", "http://127.0.0.1:9002/mcp")
    AUDIO_TOOLS_URL = os.getenv("AUDIO_TOOLS_URL", "http://127.0.0.1:9004/mcp")
    WORLD_BUILDER_URL = os.getenv("WORLD_BUILDER_URL", "http://127.0.0.1:8001")
    NARRATIVE_DIRECTOR_URL = os.getenv("NARRATIVE_DIRECTOR_URL", "http://127.0.0.1:8003")
    ENDING_EVALUATOR_URL = os.getenv("ENDING_EVALUATOR_URL", "http://127.0.0.1:8004")
    CHARACTER_DIRECTOR_URL = os.getenv("CHARACTER_DIRECTOR_URL", "http://127.0.0.1:8002")

    # Grafana is never exposed to the browser directly: it is reached only through
    # the admin-gated proxy in routers/admin.py. GRAFANA_SUBPATH must equal the
    # path in the container's GF_SERVER_ROOT_URL, because Grafana runs with
    # serve_from_sub_path=true and therefore expects that prefix on every request.
    GRAFANA_URL = os.getenv("GRAFANA_URL", "http://grafana:3000")
    GRAFANA_SUBPATH = "/api/admin/grafana"

    # The cookie carries the session. Over plain HTTP it is readable in transit,
    # so production may not turn this off: COOKIE_SECURE=false there refuses to
    # start rather than quietly downgrading every visitor's session.
    COOKIE_SECURE = required_bool("COOKIE_SECURE", dev_default=False, prod_value=True)

    # Site-wide turns admitted per UTC day, admin included. The budget this
    # protects is about $0.50/day; a measured turn is ~$0.005, so production runs
    # 50. Admin is capped too, because a stolen admin token must buy a bounded
    # amount of OpenAI credit, not an unbounded one -- the cap defends the bank
    # account, and an attacker is exactly who would exceed it.
    #
    # The dev default is deliberately far above anything development or the
    # end-to-end suite can reach (the suite plays ~9 turns a run), so the cap
    # never fires by accident and a run that DOES hit it is a real finding.
    DAILY_TURN_CAP = required_int("DAILY_TURN_CAP", dev_default=10_000)


settings = Settings()
