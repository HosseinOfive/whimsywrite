"""
Creates the  database schema.
Run this once against a fresh database to build all six tables.

Usage (from project root, with gateway venv active):
    python scripts/create_tables.py
"""
import asyncio
import os
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
from dotenv import load_dotenv

# A host-side script, so it loads .env explicitly and by path. The gateway no
# longer does: a .env reaching an image would re-supply the dev defaults that
# gateway/config.py exists to refuse.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# One DSN, not five parts -- the same variable the gateway and character-tools
# read. The hard-coded dev password this replaced was a credential in the repo
# that a mis-set environment would silently fall back to.
DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise SystemExit(
        "DATABASE_URL is not set. Put it in .env, or pass it on the command line:\n"
        "  DATABASE_URL=postgresql://postgres:PASSWORD@localhost:5432/storyforge \\\n"
        "    python scripts/create_tables.py"
    )

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    tier VARCHAR(20) DEFAULT 'free',
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS genres (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL,
    description TEXT,
    tier_required VARCHAR(20) DEFAULT 'free',
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS games (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    genre_id UUID REFERENCES genres(id),
    title VARCHAR(255) NOT NULL,
    progress INTEGER DEFAULT 0,
    status VARCHAR(20) DEFAULT 'active',
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS agent_states (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_id UUID REFERENCES games(id) ON DELETE CASCADE,
    world_facts JSONB DEFAULT '[]',
    characters JSONB DEFAULT '[]',
    turn_count INTEGER DEFAULT 0,
    updated_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS turns (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_id UUID NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    turn_number INTEGER NOT NULL,
    user_choice TEXT,
    story_segment TEXT NOT NULL,
    choices JSONB NOT NULL,
    progress_delta INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT NOW(),
    CONSTRAINT turns_game_turn_unique UNIQUE (game_id, turn_number)
);

CREATE TABLE IF NOT EXISTS audio_cache (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    turn_id UUID REFERENCES turns(id) ON DELETE CASCADE,
    audio_url TEXT NOT NULL,
    expires_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP DEFAULT NOW()
);

ALTER TABLE games ADD COLUMN IF NOT EXISTS ending_summary TEXT;
ALTER TABLE games ADD COLUMN IF NOT EXISTS ending_type VARCHAR(20);
"""

async def main():
    conn = await asyncpg.connect(DATABASE_URL)
    # Host and database only. Never print the DSN itself: it carries the password.
    target = urlsplit(DATABASE_URL)
    print(f"Connected to {target.path.lstrip('/')} at {target.hostname}:{target.port}")
    try:
        await conn.execute(SCHEMA)
        print("Schema created (or already existed). All six tables are ready.")
    finally:
        await conn.close()
        print("Connection closed.")


if __name__ == "__main__":
    asyncio.run(main())