# scripts/seed_genres.py
"""
Seeds the genres table so games have a genre_id to reference.

Idempotent: safe to run repeatedly. The genres table has no UNIQUE
constraint on `name`, so a naive INSERT would create duplicates on a
re-run. We guard each insert with an existence check instead -- same
spirit as create_tables.py's "IF NOT EXISTS".
"""
import asyncio
from pathlib import Path

import asyncpg
from dotenv import load_dotenv

# This is a HOST-SIDE script, and gateway.config no longer reads .env itself --
# a .env reaching an image would re-supply every dev default and defeat the
# fail-closed defaults there. So the script that genuinely wants .env loads it,
# explicitly and by path. It must happen BEFORE the import below, because
# gateway.config resolves the whole environment at import time.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from gateway.config import settings  # noqa: E402  (must follow load_dotenv)

# Spec Section 5: fantasy + cyberpunk are free, horror is premium.
GENRES = [
    {
        "name": "cyberpunk",
        "description": "Neon-soaked megacities ruled by corporations.",
        "tier_required": "free",
    },
    {
        "name": "fantasy",
        "description": "Kingdoms, magic, and ancient creatures.",
        "tier_required": "free",
    },
    {
        "name": "horror",
        "description": "Something is wrong, and it knows your name.",
        "tier_required": "premium",
    },
]


async def main():
    # settings.DATABASE_URL is the single source of truth for the DSN --
    # one variable, the same one the gateway and create_tables.py read.
    # Reusing it means there's ONE place the connection string is defined.
    conn = await asyncpg.connect(settings.DATABASE_URL)
    try:
        for genre in GENRES:
            # Has this genre already been seeded? ($1 is parameterized --
            # never string-concat values into SQL, same rule as your auth routes.)
            existing = await conn.fetchval(
                "SELECT id FROM genres WHERE name = $1", genre["name"]
            )
            if existing:
                print(f"skip  {genre['name']} (already exists)")
                continue

            await conn.execute(
                """
                INSERT INTO genres (name, description, tier_required)
                VALUES ($1, $2, $3)
                """,
                genre["name"], genre["description"], genre["tier_required"],
            )
            print(f"added {genre['name']} ({genre['tier_required']})")
    finally:
        # Always close, even if something above raised. A leaked connection
        # holds a slot in Postgres's connection limit.
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())