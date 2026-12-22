"""The fail-closed environment primitives, on their own.

Moved out of gateway/config.py in Phase 9 step 3, when a SECOND consumer
appeared: gateway/migrate.py, which runs in its own tiny image and needs
DATABASE_URL and nothing else.

Importing gateway.config would have given it everything, because `Settings` is a
plain class whose body executes on import -- so the migration container would
have had to be handed JWT_SECRET, REDIS_URL and DAILY_TURN_CAP to satisfy
variables it never reads. Handing the JWT signing key to a container whose job
is `CREATE TABLE IF NOT EXISTS` is not a trade-off, it is just wrong.

The alternative was a third copy of the allowlist, and the allowlist is the one
thing in this project that must not be copied: CLAUDE.md's standing rule is
"never reintroduce os.getenv(\"APP_ENV\", \"development\")", and every copy is
another place for a permissive default to come back. One definition, two
importers.

This is a pure move. Nothing that imported `settings` from gateway.config
changed, config.py re-exports these names, and scripts/check_fake_guards.sh
boots the images across the whole matrix to prove the behaviour is identical.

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
from all build contexts (.dockerignore) AND never read by the runtime.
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
