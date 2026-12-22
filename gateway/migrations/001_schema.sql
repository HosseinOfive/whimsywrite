-- The schema. Idempotent by construction: every statement is IF NOT EXISTS, so
-- running this against a database that already has it is a no-op, which is what
-- lets it run on every deploy rather than once by hand.
--
-- This is the ONE copy of the DDL. scripts/create_tables.py used to hold it and
-- now reads this file, because two copies of a schema diverge the first time
-- someone is in a hurry.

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

-- Added after the tables existed, which is why they are ALTERs rather than
-- columns above: a database created before Phase 5 still needs them, and one
-- created after must not be told twice.
ALTER TABLE games ADD COLUMN IF NOT EXISTS ending_summary TEXT;
ALTER TABLE games ADD COLUMN IF NOT EXISTS ending_type VARCHAR(20);
