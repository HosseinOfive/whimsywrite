"""Bring the database up to the schema this commit expects, then exit.

    python -I -m gateway.migrate

Runs as a one-shot `migrate` service that api and character-tools wait on with
`condition: service_completed_successfully`, so development, CI and production
bootstrap by the same path. Phase 9 step 3's first CI run is why this exists:
every test that registered failed in 1.4s with "WhimsyWrite couldn't be
reached", and the api log said

    asyncpg.exceptions.UndefinedTableError: relation "users" does not exist

Nothing in the stack had ever created the schema. It worked on every developer
machine because create_tables.py and seed_genres.py had been run BY HAND against
a volume that then persisted for months -- so the gap was invisible exactly
where it mattered: a fresh volume. CI found it; production's first deploy would
have found it next.

SAFE ON EVERY DEPLOY, and that is checked rather than intended:

  * every statement is IF NOT EXISTS or INSERT ... WHERE NOT EXISTS
  * _refuse_destructive() rejects a migration file containing DROP, TRUNCATE or
    DELETE FROM before anything is sent to the server. A migration that can
    destroy data must not be something a deploy runs unattended, and the day
    someone needs one is the day they should have to delete this guard and
    explain why in the diff.

ALL FILES IN ONE TRANSACTION. Postgres has transactional DDL, so a failure
halfway through leaves the database exactly as it was rather than half-migrated
-- which, for something that runs before every boot, is the difference between
"retry the deploy" and "work out by hand which statements landed".

It imports gateway.env, NOT gateway.config: `Settings` resolves JWT_SECRET,
REDIS_URL and DAILY_TURN_CAP at import time, and a container whose whole job is
CREATE TABLE IF NOT EXISTS has no business holding the JWT signing key.
"""
import asyncio
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg

from gateway.env import required

MIGRATIONS = Path(__file__).resolve().parent / "migrations"

# Statement-initial keywords only. `ON DELETE CASCADE` appears three times in
# 001_schema.sql and is not destructive -- it is a constraint -- so matching a
# bare DELETE would reject the schema it is meant to protect.
DESTRUCTIVE = re.compile(
    r"\b(DROP\s+(TABLE|COLUMN|DATABASE|SCHEMA|INDEX|CONSTRAINT)|TRUNCATE|DELETE\s+FROM)\b",
    re.IGNORECASE,
)


def _refuse_destructive(path: Path, sql: str) -> None:
    match = DESTRUCTIVE.search(sql)
    if match:
        raise SystemExit(
            f"{path.name} contains {match.group(0)!r}. Migrations here run "
            f"unattended before every boot, in development, CI and production, "
            f"so they may not destroy data. Refusing to run any of them."
        )


def load() -> list[tuple[Path, str]]:
    if not MIGRATIONS.is_dir():
        raise SystemExit(f"no migrations directory at {MIGRATIONS}")
    files = sorted(MIGRATIONS.glob("*.sql"))
    if not files:
        raise SystemExit(f"no .sql files in {MIGRATIONS}")

    loaded = []
    for path in files:
        sql = path.read_text()
        _refuse_destructive(path, sql)
        loaded.append((path, sql))
    return loaded


async def main() -> int:
    # The same fail-closed primitive the gateway uses, with the same dev
    # default and the same refusal outside {development, test}. One variable,
    # one allowlist, no second copy.
    database_url = required(
        "DATABASE_URL",
        "postgresql://postgres:storyforge_dev_pw_2026@localhost:5432/storyforge",
    )

    files = load()

    conn = await asyncpg.connect(database_url)
    # Host and database only. Never the DSN: it carries the password, and this
    # runs in CI where logs are an artefact.
    target = urlsplit(database_url)
    print(f"migrate: {target.path.lstrip('/')} at {target.hostname}:{target.port}")
    try:
        async with conn.transaction():
            for path, sql in files:
                await conn.execute(sql)
                print(f"migrate: applied {path.name}")

        genres = await conn.fetchval("SELECT count(*) FROM genres")
        tables = await conn.fetchval(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_schema = 'public'"
        )
        print(f"migrate: {tables} tables, {genres} genres. Up to date.")
    finally:
        await conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
