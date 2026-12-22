"""Gateway configuration: the Settings object the gateway reads.

The fail-closed primitives this builds on -- the {"development", "test"}
allowlist, `required`, `required_bool`, `required_int` -- moved to
gateway/env.py in Phase 9 step 3, so that gateway/migrate.py could use them in
a container that must NOT be given JWT_SECRET. See that module for the full
reasoning. They are re-exported here, so `from gateway.config import required`
keeps working and no caller had to change.

Everything below resolves at import time. That is deliberate: a misconfigured
deployment fails at startup with a named variable, not on the first request
that happens to need it.
"""
import os

from gateway.env import (  # noqa: F401  (re-exported for existing callers)
    APP_ENV,
    IS_DEV,
    _DEV_ENVS,
    _env_label,
    required,
    required_bool,
    required_int,
)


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
