"""Apply the schema from the host, against whatever .env points at.

    python scripts/create_tables.py

The DDL ITSELF IS NO LONGER HERE. It lives in gateway/migrations/*.sql, which
is what the one-shot `migrate` service applies in development, CI and
production. This script is the host-side door to the same files, for the case
where you want to migrate a database without bringing the stack up -- pointing
at an RDS endpoint from a laptop, say.

Phase 9 step 3 moved it. The schema used to be a Python string in this file and
was applied BY HAND, which is why a fresh Postgres volume in CI came up with no
tables at all and every registration 500ed with `relation "users" does not
exist`. Two copies of a schema diverge the first time someone is in a hurry; one
copy, applied by something the stack runs on every boot, cannot.

The ordinary way to migrate is now:

    docker compose up -d                       # migrate runs, then api waits for it
    docker compose run --rm migrate            # or on demand, idempotently
"""
import asyncio
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS = ROOT / "gateway" / "migrations"

# A host-side script, so it loads .env explicitly and by path. The gateway no
# longer does: a .env reaching an image would re-supply the dev defaults that
# gateway/env.py exists to refuse.
load_dotenv(ROOT / ".env")

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise SystemExit(
        "DATABASE_URL is not set. Put it in .env, or pass it on the command line:\n"
        "  DATABASE_URL=postgresql://postgres:PASSWORD@localhost:5432/storyforge \\\n"
        "    python scripts/create_tables.py"
    )


async def main() -> int:
    files = sorted(MIGRATIONS.glob("*.sql"))
    if not files:
        raise SystemExit(f"no .sql files in {MIGRATIONS}")

    conn = await asyncpg.connect(DATABASE_URL)
    # Host and database only. Never print the DSN itself: it carries the password.
    target = urlsplit(DATABASE_URL)
    print(f"Connected to {target.path.lstrip('/')} at {target.hostname}:{target.port}")
    try:
        # One transaction, as gateway/migrate.py does: Postgres has
        # transactional DDL, so a failure halfway leaves nothing half-applied.
        async with conn.transaction():
            for path in files:
                await conn.execute(path.read_text())
                print(f"applied {path.name}")
        print("Schema and reference data are up to date (or already were).")
    finally:
        await conn.close()
        print("Connection closed.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
