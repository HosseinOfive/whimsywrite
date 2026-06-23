# scripts/seed_genres.py
"""
Seeds the genres table so games have a genre_id to reference.

Idempotent: safe to run repeatedly. The genres table has no UNIQUE
constraint on `name`, so a naive INSERT would create duplicates on a
re-run. We guard each insert with an existence check instead -- same
spirit as create_tables.py's "IF NOT EXISTS".
"""
import asyncio

import asyncpg

from gateway.config import settings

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
    # settings.database_url is the single source of truth for the DSN --
    # the same one your gateway and create_tables.py logic resolve to.
    # Reusing it means there's ONE place the connection string is defined.
    conn = await asyncpg.connect(settings.database_url)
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