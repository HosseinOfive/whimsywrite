# StoryForge 2.0 — Full Project Specification

**Author:** Hossein Nejatian  
**Version:** 1.0  
**Status:** Ready for Development  

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [System Architecture](#2-system-architecture)
3. [Technology Stack](#3-technology-stack)
4. [Database Schema](#4-database-schema)
5. [RBAC — User Tiers](#5-rbac--user-tiers)
6. [MCP Servers](#6-mcp-servers)
7. [A2A Agent Services](#7-a2a-agent-services)
8. [LangGraph Orchestration](#8-langgraph-orchestration)
9. [FastAPI Gateway](#9-fastapi-gateway)
10. [Redis Caching Strategy](#10-redis-caching-strategy)
11. [Pinecone Vector Database](#11-pinecone-vector-database)
12. [Observability — Prometheus & Grafana](#12-observability--prometheus--grafana)
13. [Frontend — Next.js](#13-frontend--nextjs)
14. [Docker Setup](#14-docker-setup)
15. [Folder Structure](#15-folder-structure)
16. [Build Order — Week by Week](#16-build-order--week-by-week)
17. [Environment Variables](#17-environment-variables)
18. [Deployment — AWS](#18-deployment--aws)

---

## 1. Project Overview

### What is StoryForge 2.0?

StoryForge 2.0 is a **distributed multi-agent AI narrative engine** where users play interactive branching stories powered by a team of four specialized AI agents working together behind the scenes.

From the user's perspective it is simple: log in, pick a genre, make choices, watch the story unfold. From the engineering perspective it is a production-grade distributed system built on the latest AI infrastructure standards.

### What makes it senior-level?

- **Multi-agent orchestration** via LangGraph — four agents with distinct jobs collaborate on every story turn
- **A2A protocol** — each agent runs as an independent service communicating via Agent-to-Agent protocol
- **MCP servers** — all external tools (OpenAI, Pinecone, PostgreSQL, Redis) are exposed as Model Context Protocol tool servers
- **RAG** — a vector database stores lore documents per genre; the World Builder agent retrieves relevant lore before each turn
- **RBAC** — access control enforced at the vector database layer, not just the frontend
- **Observability** — Prometheus tracks per-agent latency, token cost, and cache hit rates; Grafana displays live dashboards
- **Redis caching** — story segments and TTS audio cached to reduce OpenAI costs
- **Full Docker containerization** — one command spins up the entire system

### The User Experience

```
User opens the site
→ Creates an account or logs in
→ Picks a genre (Cyberpunk, Fantasy, Horror)
→ Gives their story a title
→ Reads the opening scene
→ Picks one of 3 choices
→ Story continues based on the choice
→ Repeats until the story ends naturally or progress hits 100
→ Premium users hear the story narrated out loud via TTS
```

---

## 2. System Architecture

### Full Request Flow

```
User opens browser (Next.js frontend)
→ FastAPI Gateway receives the request
→ JWT Auth Middleware verifies the token
→ RBAC Middleware checks the user tier
→ LangGraph Orchestrator kicks off the agent pipeline
    → Calls World Builder Service via A2A
        → World Builder calls search_lore via MCP → Pinecone
        → World Builder calls embed_text via MCP → OpenAI Embeddings
    → Calls Character Director Service via A2A
        → Character Director calls get_characters via MCP → PostgreSQL
        → Character Director calls update_characters via MCP → PostgreSQL
    → Calls Narrative Director Service via A2A
        → Narrative Director calls generate_story via MCP → OpenAI GPT-4o
        → Narrative Director calls search_lore via MCP → Pinecone
    → Calls Ending Evaluator Service via A2A
        → Ending Evaluator calls check_progress via MCP → logic
        → Ending Evaluator calls generate_ending via MCP → OpenAI GPT-4o (if ending)
→ LangGraph assembles the final story segment from all agent outputs
→ Redis caches the result
→ PostgreSQL saves the turn permanently
→ Prometheus records per-agent latency and token cost
→ TTS narration generated and cached if user is Premium
→ Response returned to the user's browser
```

### Services Map

```
Port 3000  → Next.js Frontend
Port 8000  → FastAPI API Gateway
Port 8001  → World Builder Agent (A2A Service)
Port 8002  → Character Director Agent (A2A Service)
Port 8003  → Narrative Director Agent (A2A Service)
Port 8004  → Ending Evaluator Agent (A2A Service)
Port 9001  → MCP Story Tools Server
Port 9002  → MCP Knowledge Tools Server
Port 9003  → MCP Character Tools Server
Port 9004  → MCP Audio Tools Server
Port 5432  → PostgreSQL
Port 6379  → Redis
Port 9090  → Prometheus
Port 3001  → Grafana
```

---

## 3. Technology Stack

| Layer | Technology | Purpose |
|---|---|---|
| Frontend | Next.js 14 + Tailwind CSS | User interface |
| Backend Gateway | FastAPI (Python) | Main API, auth, orchestration |
| AI Orchestration | LangGraph | Stateful multi-agent pipeline |
| Agent Communication | A2A Protocol | Inter-agent HTTP communication |
| Tool Access | MCP (Model Context Protocol) | Standardized tool access for agents |
| AI Model | OpenAI GPT-4o | Story generation |
| TTS | OpenAI TTS API | Audio narration for premium users |
| Vector Database | Pinecone | Lore document storage and retrieval |
| Primary Database | PostgreSQL 16 | Persistent story and user data |
| Caching | Redis 7 | Story segment and audio caching |
| Auth | JWT + bcrypt | User authentication |
| Observability | Prometheus + Grafana | Metrics and dashboards |
| Containers | Docker + docker-compose | Full system containerization |
| Cloud Hosting | AWS Elastic Beanstalk | Production deployment |
| Domain | Namecheap | whimsywrite.hpnejatian.com subdomain |

---

## 4. Database Schema

### Overview

Six tables. Design them before writing any backend code.

```sql
-- ============================================================
-- 1. USERS
-- ============================================================
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    tier VARCHAR(20) DEFAULT 'free',
    -- tier values: 'free', 'premium', 'admin'
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- ============================================================
-- 2. GENRES
-- ============================================================
-- Seeded by admin on first deployment
-- New genres added via admin upload flow
CREATE TABLE genres (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL,
    -- example values: 'cyberpunk', 'fantasy', 'horror'
    description TEXT,
    tier_required VARCHAR(20) DEFAULT 'free',
    -- 'free' = available to all users
    -- 'premium' = premium and admin only
    created_at TIMESTAMP DEFAULT NOW()
);

-- ============================================================
-- 3. GAMES
-- ============================================================
-- One row per story session
CREATE TABLE games (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    genre_id UUID REFERENCES genres(id),
    title VARCHAR(255) NOT NULL,
    progress INTEGER DEFAULT 0,
    -- progress scale: 0 to 100
    -- when progress hits 100 the story ends
    status VARCHAR(20) DEFAULT 'active',
    -- status values: 'active', 'ended'
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- ============================================================
-- 4. AGENT STATES
-- ============================================================
-- LangGraph state persisted between turns
-- One row per game, updated every turn
CREATE TABLE agent_states (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_id UUID REFERENCES games(id) ON DELETE CASCADE,
    world_facts JSONB DEFAULT '[]',
    -- array of strings: facts the World Builder has established
    -- example: ["The city of Neo-Tokyo is ruled by MegaCorp", "Rain never stops"]
    characters JSONB DEFAULT '[]',
    -- array of objects: {name, personality, relationship, last_seen_turn}
    turn_count INTEGER DEFAULT 0,
    updated_at TIMESTAMP DEFAULT NOW()
);

-- ============================================================
-- 5. TURNS
-- ============================================================
-- One row per story exchange (user choice + AI response)
CREATE TABLE turns (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_id UUID REFERENCES games(id) ON DELETE CASCADE,
    turn_number INTEGER NOT NULL,
    user_choice TEXT,
    -- null on the first turn (opening scene has no prior choice)
    story_segment TEXT NOT NULL,
    -- the AI-generated story text for this turn
    choices JSONB NOT NULL,
    -- array of 3 strings: the choices shown to the user after this turn
    progress_delta INTEGER DEFAULT 0,
    -- how much progress this turn added (0 to 20 typically)
    created_at TIMESTAMP DEFAULT NOW()
);

-- ============================================================
-- 6. AUDIO CACHE
-- ============================================================
-- Tracks TTS narration files to avoid regenerating them
CREATE TABLE audio_cache (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    turn_id UUID REFERENCES turns(id) ON DELETE CASCADE,
    audio_url TEXT NOT NULL,
    -- S3 URL or local file path
    expires_at TIMESTAMP NOT NULL,
    -- set to NOW() + 24 hours on creation
    created_at TIMESTAMP DEFAULT NOW()
);
```

### Cascade Delete Order

When a user is deleted:
1. User deleted → games cascade delete
2. Games deleted → turns cascade delete
3. Games deleted → agent_states cascade delete
4. Turns deleted → audio_cache cascade delete

### Key Design Decisions

- UUIDs instead of integer IDs — avoids sequential ID enumeration attacks
- JSONB for world_facts and characters — flexible schema that grows without migrations
- progress_delta per turn — allows analytics on which story moments drive the most progress
- audio_cache separate from turns — audio is ephemeral; story content is permanent

---

## 5. RBAC — User Tiers

### Three Tiers

| Feature | Free | Premium | Admin |
|---|---|---|---|
| Available genres | 2 (fantasy, cyberpunk) | All genres | All genres |
| Max turns per story | 10 | Unlimited | Unlimited |
| Concurrent active games | 1 | 5 | Unlimited |
| TTS audio narration | No | Yes | Yes |
| Upload lore documents | No | No | Yes |
| View Grafana dashboard | No | No | Yes |

### Where RBAC is Enforced

RBAC is enforced in three places, not one:

**Layer 1 — FastAPI Middleware**
Checks the user's JWT tier claim before the request reaches any route handler.

**Layer 2 — Pinecone Filter (Vector DB Layer)**
When the World Builder agent searches for lore, it passes a metadata filter:
```python
filter={"genre": genre, "tier_required": {"$in": allowed_tiers}}
```
Free users cannot retrieve premium lore documents even if they craft a clever prompt. The restriction is mathematical, not just logical.

**Layer 3 — Frontend Gating**
Premium features are hidden in the UI for free users. This is purely for UX — it does not replace backend enforcement.

### Known defect — an unexpected tier value breaks every turn

> Found during Phase 7 regression testing. **Not yet fixed.**

A `users.tier` value outside `{free, premium, admin}` makes every turn return
**502**. The agents' `Tier = Literal["free", "premium", "admin"]` rejects the payload,
so `world_builder` degrades (best-effort) and `narrative_director` fails hard
(essential) → `AgentError` → 502 *"The story engine is temporarily unavailable."*

That `Literal` is **load-bearing**. Without it, `MAX_TURNS[req.user_tier]` in the
Ending Evaluator and `TIER_ACCESS[user_tier]` in Knowledge Tools would raise
`KeyError`. Failing closed on an unknown tier is correct — silently treating `gold` as
`free` would grant the wrong access.

The defect is the **diagnosis**, not the refusal: a permanent data/config error is
reported to the user as a transient outage, and nothing at the gateway validates the
tier claim at the JWT boundary. A JWT with no `tier` claim at all raises `KeyError` in
`get_current_user` → 500.

**Fix:** validate `payload["tier"]` against the known set in `get_current_user` and
return a clear, specific error. Note that metrics already handle junk tiers correctly
— `normalize_tier()` collapses anything unrecognised to `"unknown"`, verified against
`"gold"`, `""` and `"admin'; DROP TABLE users;--"` with zero new series minted — so
this is a business-logic gap, not an observability one. Phase 7's panel 6 located it
immediately via a spike in `narrative_director` essential errors.

### RBAC Middleware Implementation

```python
# gateway/middleware/rbac.py

from functools import wraps
from fastapi import HTTPException, Depends
from .auth import get_current_user

TIER_HIERARCHY = {"free": 0, "premium": 1, "admin": 2}

def require_tier(minimum_tier: str):
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, current_user=Depends(get_current_user), **kwargs):
            user_level = TIER_HIERARCHY.get(current_user.tier, 0)
            required_level = TIER_HIERARCHY.get(minimum_tier, 0)
            if user_level < required_level:
                raise HTTPException(
                    status_code=403,
                    detail=f"This feature requires {minimum_tier} tier or above."
                )
            return await func(*args, current_user=current_user, **kwargs)
        return wrapper
    return decorator

# Usage on a route:
@router.post("/narrate/{turn_id}")
@require_tier("premium")
async def narrate_turn(turn_id: str, current_user=Depends(get_current_user)):
    ...
```

---

## 6. MCP Servers

### What is MCP?

Model Context Protocol is an open standard (built by Anthropic) for giving AI agents access to external tools in a standardized way. Instead of agents calling APIs directly, they request named tools through MCP servers.

This means agents are decoupled from implementation details. If you swap Pinecone for Weaviate, only the MCP server changes — the agents stay the same.

### MCP Server 1 — Story Tools (Port 9001)

Handles all OpenAI calls for story generation.

```python
# mcp_servers/story_tools/main.py

from mcp.server import Server
from mcp.server.models import InitializationOptions
import openai

server = Server("story-tools")

@server.call_tool()
async def generate_story(
    prompt: str,
    world_facts: list[str],
    characters: list[dict],
    retrieved_lore: list[str],
    genre: str,
    progress: int
) -> dict:
    """
    Generates the next story segment and 3 user choices.
    Returns: {story_segment: str, choices: list[str], progress_delta: int}
    """
    system_prompt = f"""
    You are a master storyteller for a {genre} interactive story.
    
    Established world facts:
    {chr(10).join(world_facts)}
    
    Active characters:
    {characters}
    
    Relevant lore retrieved:
    {chr(10).join(retrieved_lore)}
    
    Rules:
    - Write 150-200 words for the story segment
    - Never contradict established world facts
    - Keep characters consistent with their defined personalities
    - End with exactly 3 short choices for the user
    - Assign a progress_delta between 5 and 15
    - Respond ONLY in valid JSON matching this schema:
      {{"story_segment": "...", "choices": ["...", "...", "..."], "progress_delta": 10}}
    """
    
    response = await openai.chat.completions.acreate(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"The user chose: {prompt}. Current progress: {progress}/100."}
        ],
        response_format={"type": "json_object"}
    )
    
    return response.choices[0].message.content

@server.call_tool()
async def generate_ending(
    full_history: list[dict],
    world_facts: list[str],
    characters: list[dict],
    genre: str
) -> str:
    """
    Generates a full story ending summary.
    Called only when progress >= 100 or AI decides story is complete.
    Returns: ending_text (string, 300-400 words)
    """
    history_text = "\n".join([
        f"Turn {t['turn_number']}: {t['story_segment']}"
        for t in full_history
    ])
    
    response = await openai.chat.completions.acreate(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": f"You are concluding a {genre} story. Write a satisfying 300-400 word ending that summarizes the full journey and provides closure."},
            {"role": "user", "content": f"Story history:\n{history_text}\n\nWorld facts: {world_facts}\n\nCharacters: {characters}"}
        ]
    )
    
    return response.choices[0].message.content

@server.call_tool()
async def check_ending(progress: int, turn_count: int, max_turns: int) -> bool:
    """
    Determines if the story should end based on progress and turn count.
    Returns: True if story should end, False otherwise.
    """
    return progress >= 100 or turn_count >= max_turns
```

### MCP Server 2 — Knowledge Tools (Port 9002)

Handles all Pinecone vector database operations. RBAC is enforced here at the vector layer.

```python
# mcp_servers/knowledge_tools/main.py

from mcp.server import Server
import pinecone
import openai

server = Server("knowledge-tools")

TIER_FILTER_MAP = {
    "free":    ["free"],
    "premium": ["free", "premium"],
    "admin":   ["free", "premium", "admin"]
}

@server.call_tool()
async def search_lore(query: str, genre: str, user_tier: str, top_k: int = 5) -> list[str]:
    """
    Searches Pinecone for lore documents relevant to the query.
    RBAC is enforced here: free users cannot retrieve premium lore.
    Returns: list of relevant text chunks
    """
    # Embed the query
    embedding_response = await openai.embeddings.acreate(
        model="text-embedding-3-small",
        input=query
    )
    query_vector = embedding_response.data[0].embedding
    
    # Pinecone metadata filter enforces RBAC at vector layer
    allowed_tiers = TIER_FILTER_MAP.get(user_tier, ["free"])
    
    results = pinecone_index.query(
        vector=query_vector,
        filter={
            "genre": {"$eq": genre},
            "tier_required": {"$in": allowed_tiers}
        },
        top_k=top_k,
        include_metadata=True
    )
    
    return [match.metadata["text"] for match in results.matches]

@server.call_tool()
async def embed_text(text: str) -> list[float]:
    """
    Converts text to a vector embedding.
    Used by the World Builder to embed new world facts for storage.
    Returns: embedding vector (list of floats)
    """
    response = await openai.embeddings.acreate(
        model="text-embedding-3-small",
        input=text
    )
    return response.data[0].embedding

@server.call_tool()
async def upload_lore(text: str, genre: str, document_name: str, tier_required: str = "free") -> bool:
    """
    Admin-only. Uploads a lore document chunk to Pinecone.
    Returns: True on success
    """
    embedding = await embed_text(text)
    
    pinecone_index.upsert(vectors=[{
        "id": f"{genre}_{document_name}_{hash(text)}",
        "values": embedding,
        "metadata": {
            "text": text,
            "genre": genre,
            "document": document_name,
            "tier_required": tier_required
        }
    }])
    
    return True
```

### MCP Server 3 — Character Tools (Port 9003)

Handles all character state reads and writes to PostgreSQL.

```python
# mcp_servers/character_tools/main.py

from mcp.server import Server
import asyncpg

server = Server("character-tools")

@server.call_tool()
async def get_characters(game_id: str) -> list[dict]:
    """
    Retrieves current character state for a game.
    Returns: list of character objects with name, personality, relationship
    """
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT characters FROM agent_states WHERE game_id = $1",
            game_id
        )
    return row["characters"] if row else []

@server.call_tool()
async def update_characters(game_id: str, updated_characters: list[dict]) -> bool:
    """
    Updates character state after a turn.
    Returns: True on success
    """
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_states SET characters = $1, updated_at = NOW() WHERE game_id = $2",
            updated_characters, game_id
        )
    return True

@server.call_tool()
async def get_world_facts(game_id: str) -> list[str]:
    """
    Retrieves established world facts for a game.
    Returns: list of fact strings
    """
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT world_facts FROM agent_states WHERE game_id = $1",
            game_id
        )
    return row["world_facts"] if row else []

@server.call_tool()
async def update_world_facts(game_id: str, new_facts: list[str]) -> bool:
    """
    Appends new world facts established during a turn.
    Returns: True on success
    """
    async with db_pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE agent_states 
            SET world_facts = world_facts || $1::jsonb,
                updated_at = NOW()
            WHERE game_id = $2
            """,
            new_facts, game_id
        )
    return True
```

### MCP Server 4 — Audio Tools (Port 9004)

Handles TTS generation and audio caching.

```python
# mcp_servers/audio_tools/main.py

from mcp.server import Server
import openai
import redis

server = Server("audio-tools")

@server.call_tool()
async def generate_narration(text: str, turn_id: str) -> str:
    """
    Generates TTS audio for a story segment.
    Checks Redis cache first before calling OpenAI TTS.
    Returns: audio URL (S3 or local path)
    """
    cache_key = f"audio:{turn_id}"
    
    # Check Redis cache first
    cached = redis_client.get(cache_key)
    if cached:
        return cached.decode()
    
    # Generate new audio via OpenAI TTS
    response = await openai.audio.speech.acreate(
        model="tts-1",
        voice="onyx",
        input=text
    )
    
    # Save audio file and get URL
    audio_path = f"/audio/{turn_id}.mp3"
    with open(audio_path, "wb") as f:
        f.write(response.content)
    
    # Cache in Redis for 24 hours
    redis_client.setex(cache_key, 86400, audio_path)
    
    return audio_path

@server.call_tool()
async def get_cached_audio(turn_id: str) -> str | None:
    """
    Checks if audio for a turn is already cached.
    Returns: audio URL if cached, None if not
    """
    cache_key = f"audio:{turn_id}"
    cached = redis_client.get(cache_key)
    return cached.decode() if cached else None
```

---

## 7. A2A Agent Services

### What is A2A?

Agent-to-Agent (A2A) protocol is a standard for how AI agents communicate with each other across independent services. Instead of all four agents being functions inside one codebase, each is a fully independent service with its own A2A endpoint.

The LangGraph orchestrator in the gateway sends HTTP requests to each agent service. Each agent does its job, uses MCP tools, and returns an updated state.

### A2A Request/Response Schema

All four agents use the same schema:

```python
# Shared Pydantic models used by all agent services

from pydantic import BaseModel
from typing import Optional
import uuid

class A2ARequest(BaseModel):
    task_id: str                    # unique ID for this request (UUID)
    input: dict                     # current StoryState
    context: dict                   # user_tier, game_id, genre

class A2AResponse(BaseModel):
    task_id: str                    # echoes back the request task_id
    output: dict                    # updated StoryState fields
    status: str                     # 'completed' or 'failed'
    error: Optional[str] = None     # error message if status is 'failed'
```

### Agent 1 — World Builder Service (Port 8001)

**Job:** Search Pinecone for relevant lore documents. Extract and store new world facts.

```python
# agents/world_builder/main.py

from fastapi import FastAPI
from mcp import ClientSession
import uuid

app = FastAPI()

@app.post("/a2a")
async def handle_a2a(request: A2ARequest) -> A2AResponse:
    try:
        result = await world_builder_agent(request.input, request.context)
        return A2AResponse(
            task_id=request.task_id,
            output=result,
            status="completed"
        )
    except Exception as e:
        return A2AResponse(
            task_id=request.task_id,
            output={},
            status="failed",
            error=str(e)
        )

# agents/world_builder/agent.py

async def world_builder_agent(state: dict, context: dict) -> dict:
    """
    1. Builds a search query from the user's choice and recent world facts
    2. Calls search_lore MCP tool to retrieve relevant lore from Pinecone
    3. Calls get_world_facts MCP tool to get existing facts
    4. Identifies any new facts implied by the retrieved lore
    5. Calls update_world_facts MCP tool to save new facts
    6. Returns updated state with retrieved_lore and world_facts
    """
    
    # Build search query
    recent_facts = state.get("world_facts", [])[-3:]
    query = f"{context['genre']} {state['user_choice']} {' '.join(recent_facts)}"
    
    async with mcp_session("http://knowledge-tools:9002") as session:
        # Retrieve relevant lore (RBAC enforced inside this MCP tool)
        retrieved_lore = await session.call_tool("search_lore", {
            "query": query,
            "genre": context["genre"],
            "user_tier": context["user_tier"],
            "top_k": 5
        })
        
        # Get existing world facts
        world_facts = await session.call_tool("get_world_facts", {
            "game_id": context["game_id"]
        })
    
    # Note: New facts are extracted by the Narrative Director after story generation
    # World Builder only retrieves; Narrative Director establishes new facts
    
    return {
        "retrieved_lore": retrieved_lore,
        "world_facts": world_facts
    }
```

### Agent 2 — Character Director Service (Port 8002)

**Job:** Load existing characters. After the Narrative Director generates a story segment, update character states based on what happened.

```python
# agents/character_director/agent.py

async def character_director_agent(state: dict, context: dict) -> dict:
    """
    1. Calls get_characters MCP tool to load current character states
    2. Analyzes the user's choice for character interactions
    3. Updates character relationships and states if needed
    4. Calls update_characters MCP tool to save changes
    5. Returns updated state with current characters
    
    Note: This agent runs BEFORE the Narrative Director (to inform it)
    and AGAIN AFTER (to update based on what happened in the story segment).
    LangGraph handles both passes.
    """
    
    async with mcp_session("http://character-tools:9003") as session:
        characters = await session.call_tool("get_characters", {
            "game_id": context["game_id"]
        })
    
    # If there's a story segment (second pass), update characters
    if state.get("story_segment"):
        updated_characters = await analyze_and_update_characters(
            characters=characters,
            story_segment=state["story_segment"],
            user_choice=state["user_choice"]
        )
        
        async with mcp_session("http://character-tools:9003") as session:
            await session.call_tool("update_characters", {
                "game_id": context["game_id"],
                "updated_characters": updated_characters
            })
        
        return {"characters": updated_characters}
    
    return {"characters": characters}

async def analyze_and_update_characters(
    characters: list[dict],
    story_segment: str,
    user_choice: str
) -> list[dict]:
    """
    Uses a small, cheap GPT call to analyze character changes.
    Much cheaper than full story generation — uses gpt-4o-mini.
    """
    response = await openai.chat.completions.acreate(
        model="gpt-4o-mini",
        messages=[{
            "role": "user",
            "content": f"""
            Current characters: {characters}
            User chose: {user_choice}
            Story that happened: {story_segment}
            
            Update the characters list to reflect any changes in relationships,
            status, or personality based on what happened.
            If no characters appear or change, return the list unchanged.
            Respond ONLY with the updated JSON array.
            """
        }],
        response_format={"type": "json_object"}
    )
    return response.choices[0].message.content
```

### Agent 3 — Narrative Director Service (Port 8003)

**Job:** The main story generator. Uses all context from agents 1 and 2 to write the story segment and choices.

```python
# agents/narrative_director/agent.py

async def narrative_director_agent(state: dict, context: dict) -> dict:
    """
    1. Takes all context: world_facts, characters, retrieved_lore, user_choice
    2. Calls generate_story MCP tool (which calls OpenAI GPT-4o)
    3. Parses the response: story_segment, choices, progress_delta
    4. Extracts any new world facts from the generated story
    5. Calls update_world_facts MCP tool to save new facts
    6. Returns updated state with story_segment, choices, progress_delta
    """
    
    async with mcp_session("http://story-tools:9001") as session:
        story_result = await session.call_tool("generate_story", {
            "prompt": state["user_choice"],
            "world_facts": state["world_facts"],
            "characters": state["characters"],
            "retrieved_lore": state["retrieved_lore"],
            "genre": context["genre"],
            "progress": state["progress"]
        })
    
    # story_result is a dict: {story_segment, choices, progress_delta}
    new_progress = state["progress"] + story_result["progress_delta"]
    
    # Extract new world facts from the generated story
    new_facts = await extract_new_facts(story_result["story_segment"], state["world_facts"])
    
    if new_facts:
        async with mcp_session("http://character-tools:9003") as session:
            await session.call_tool("update_world_facts", {
                "game_id": context["game_id"],
                "new_facts": new_facts
            })
    
    return {
        "story_segment": story_result["story_segment"],
        "choices": story_result["choices"],
        "progress": new_progress,
        "progress_delta": story_result["progress_delta"]
    }

async def extract_new_facts(story_segment: str, existing_facts: list[str]) -> list[str]:
    """
    Small GPT call to identify new world facts introduced in the story segment.
    Returns empty list if no new facts worth recording.
    """
    response = await openai.chat.completions.acreate(
        model="gpt-4o-mini",
        messages=[{
            "role": "user",
            "content": f"""
            Existing world facts: {existing_facts}
            
            New story segment: {story_segment}
            
            Identify any NEW facts about the world introduced in this segment
            that are not already in the existing facts list.
            Return ONLY a JSON array of strings. Return empty array [] if none.
            """
        }],
        response_format={"type": "json_object"}
    )
    return response.choices[0].message.content
```

### Agent 4 — Ending Evaluator Service (Port 8004)

**Job:** Decide if the story should end. Generate ending summary if yes.

```python
# agents/ending_evaluator/agent.py

MAX_TURNS = {
    "free": 10,
    "premium": 999,  # effectively unlimited
    "admin": 999
}

async def ending_evaluator_agent(state: dict, context: dict) -> dict:
    """
    Two ending triggers:
    1. Progress >= 100
    2. Turn count >= max_turns for user tier
    
    If ending:
    - Calls generate_ending MCP tool for full story summary
    - Sets should_end = True and ending_summary
    
    If not ending:
    - Sets should_end = False
    - Returns state unchanged
    """
    
    max_turns = MAX_TURNS.get(context["user_tier"], 10)
    
    async with mcp_session("http://story-tools:9001") as session:
        should_end = await session.call_tool("check_ending", {
            "progress": state["progress"],
            "turn_count": state["turn_count"],
            "max_turns": max_turns
        })
    
    if should_end:
        # Fetch full turn history for the ending summary
        turn_history = await get_full_history(context["game_id"])
        
        async with mcp_session("http://story-tools:9001") as session:
            ending_summary = await session.call_tool("generate_ending", {
                "full_history": turn_history,
                "world_facts": state["world_facts"],
                "characters": state["characters"],
                "genre": context["genre"]
            })
        
        return {
            "should_end": True,
            "ending_summary": ending_summary
        }
    
    return {"should_end": False, "ending_summary": None}
```

---

## 8. LangGraph Orchestration

### The Shared State Object

Every agent reads and writes to this state. LangGraph manages it across the pipeline.

```python
# gateway/orchestrator/state.py

from typing import TypedDict, Optional

class StoryState(TypedDict):
    # --- Input ---
    user_choice: str               # what the user picked this turn
    genre: str                     # story genre
    user_tier: str                 # 'free', 'premium', 'admin'
    game_id: str                   # UUID of the current game
    
    # --- World State (persisted in PostgreSQL, loaded at turn start) ---
    world_facts: list[str]         # established lore facts
    characters: list[dict]         # active characters with personality/relationship
    turn_count: int                # which turn number this is
    progress: int                  # 0 to 100
    
    # --- RAG Results (populated by World Builder) ---
    retrieved_lore: list[str]      # lore chunks from Pinecone
    
    # --- Story Output (populated by Narrative Director) ---
    story_segment: str             # the generated story text
    choices: list[str]             # 3 choices for next turn
    progress_delta: int            # how much progress this turn added
    
    # --- Ending (populated by Ending Evaluator) ---
    should_end: bool               # True if story ends this turn
    ending_summary: Optional[str]  # full story summary if ending
```

### The LangGraph Graph

```python
# gateway/orchestrator/graph.py

from langgraph.graph import StateGraph, END
import httpx
import uuid

async def call_agent(service_url: str, state: StoryState, context: dict) -> dict:
    """
    Sends an A2A request to an agent service and returns the updated state fields.
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(
            f"{service_url}/a2a",
            json={
                "task_id": str(uuid.uuid4()),
                "input": dict(state),
                "context": context
            }
        )
    
    result = response.json()
    
    if result["status"] == "failed":
        raise Exception(f"Agent at {service_url} failed: {result.get('error')}")
    
    return result["output"]

# ---- Node Functions ----
# Each node calls the corresponding A2A service and merges the result into state

async def world_builder_node(state: StoryState) -> StoryState:
    context = {"game_id": state["game_id"], "genre": state["genre"], "user_tier": state["user_tier"]}
    result = await call_agent("http://world-builder:8001", state, context)
    return {**state, **result}

async def character_director_pre_node(state: StoryState) -> StoryState:
    """First pass: load current characters before story generation."""
    context = {"game_id": state["game_id"], "genre": state["genre"], "user_tier": state["user_tier"]}
    result = await call_agent("http://character-director:8002", state, context)
    return {**state, **result}

async def narrative_director_node(state: StoryState) -> StoryState:
    context = {"game_id": state["game_id"], "genre": state["genre"], "user_tier": state["user_tier"]}
    result = await call_agent("http://narrative-director:8003", state, context)
    return {**state, **result}

async def character_director_post_node(state: StoryState) -> StoryState:
    """Second pass: update characters based on what happened in the story."""
    context = {"game_id": state["game_id"], "genre": state["genre"], "user_tier": state["user_tier"]}
    result = await call_agent("http://character-director:8002", state, context)
    return {**state, **result}

async def ending_evaluator_node(state: StoryState) -> StoryState:
    context = {"game_id": state["game_id"], "genre": state["genre"], "user_tier": state["user_tier"]}
    result = await call_agent("http://ending-evaluator:8004", state, context)
    return {**state, **result}

# ---- Graph Assembly ----

def build_story_graph():
    workflow = StateGraph(StoryState)
    
    # Add all nodes
    workflow.add_node("world_builder", world_builder_node)
    workflow.add_node("character_pre", character_director_pre_node)
    workflow.add_node("narrative_director", narrative_director_node)
    workflow.add_node("character_post", character_director_post_node)
    workflow.add_node("ending_evaluator", ending_evaluator_node)
    
    # Define the flow
    workflow.set_entry_point("world_builder")
    workflow.add_edge("world_builder", "character_pre")
    workflow.add_edge("character_pre", "narrative_director")
    workflow.add_edge("narrative_director", "character_post")
    workflow.add_edge("character_post", "ending_evaluator")
    workflow.add_edge("ending_evaluator", END)
    
    return workflow.compile()

story_graph = build_story_graph()
```

---

## 9. FastAPI Gateway

### Main Entry Point

```python
# gateway/main.py

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator
from .routers import auth, games, genres, narration, admin

app = FastAPI(title="StoryForge 2.0 API", version="2.0.0")

# CORS — allow Next.js frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "https://whimsywrite.hpnejatian.com"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Prometheus auto-instrumentation
Instrumentator().instrument(app).expose(app)

# Register routers
app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(games.router, prefix="/games", tags=["games"])
app.include_router(genres.router, prefix="/genres", tags=["genres"])
app.include_router(narration.router, prefix="/narrate", tags=["narration"])
app.include_router(admin.router, prefix="/admin", tags=["admin"])

@app.get("/health")
async def health_check():
    return {"status": "ok", "version": "2.0.0"}
```

### Key Routes

```python
# gateway/routers/games.py

@router.post("/new")
async def create_game(
    genre_id: str,
    title: str,
    current_user: User = Depends(get_current_user)
):
    """Creates a new story session. Enforces concurrent game limits by tier."""
    ...

@router.post("/{game_id}/turn")
async def submit_turn(
    game_id: str,
    choice: str,
    current_user: User = Depends(get_current_user)
):
    """
    Main story endpoint. Called every time user makes a choice.
    1. Validates game ownership and active status
    2. Loads current state from PostgreSQL
    3. Runs LangGraph pipeline
    4. Saves turn and updated state to PostgreSQL
    5. Caches result in Redis
    6. Returns story_segment, choices, progress, should_end
    """
    
    # Load current game state
    game = await get_game(game_id, current_user.id)
    agent_state = await get_agent_state(game_id)
    
    # Check Redis cache (same choice + same state might be cached)
    cache_key = f"turn:{game_id}:{agent_state.turn_count}:{hash(choice)}"
    cached = redis_client.get(cache_key)
    if cached:
        return json.loads(cached)
    
    # Build initial LangGraph state
    initial_state = StoryState(
        user_choice=choice,
        genre=game.genre.name,
        user_tier=current_user.tier,
        game_id=game_id,
        world_facts=agent_state.world_facts,
        characters=agent_state.characters,
        turn_count=agent_state.turn_count,
        progress=game.progress,
        retrieved_lore=[],
        story_segment="",
        choices=[],
        progress_delta=0,
        should_end=False,
        ending_summary=None
    )
    
    # Run the LangGraph pipeline
    with agent_latency.labels(pipeline="full").time():
        final_state = await story_graph.ainvoke(initial_state)
    
    # Save turn to PostgreSQL
    turn = await save_turn(game_id, final_state, agent_state.turn_count + 1)
    
    # Update game progress and status
    await update_game(game_id, final_state["progress"], final_state["should_end"])
    
    # Update agent state
    await update_agent_state(game_id, final_state)
    
    # Cache the result
    result = {
        "story_segment": final_state["story_segment"],
        "choices": final_state["choices"],
        "progress": final_state["progress"],
        "should_end": final_state["should_end"],
        "ending_summary": final_state["ending_summary"],
        "turn_id": str(turn.id)
    }
    redis_client.setex(cache_key, 3600, json.dumps(result))
    
    return result
```

---

## 10. Redis Caching Strategy

### What Gets Cached and Why

```python
# Two cache categories:

# 1. Story segments (1 hour TTL)
# Prevents regenerating the same story turn if the user refreshes
cache_key = f"turn:{game_id}:{turn_number}:{hash(user_choice)}"
redis_client.setex(cache_key, 3600, json.dumps(result))

# 2. TTS audio (24 hours TTL)
# OpenAI TTS costs money. Never regenerate the same audio.
cache_key = f"audio:{turn_id}"
redis_client.setex(cache_key, 86400, audio_file_path)
```

### Cache Hit/Miss Tracking for Observability

> **Superseded by what was actually built (Phases 6-7).** There is **no Redis
> story-turn cache**. The snippet below was the plan; the built system is different
> and better, so do not reinstate it.
>
> The Phase 6 **idempotent replay is** the story-turn cache. A submit whose
> `turn_number` equals the current `turn_count` replays the committed turn straight
> from Postgres without calling OpenAI — which is the saving a Redis cache was meant
> to deliver, except Postgres is already the source of truth, so there is no second
> copy to invalidate or go stale. Hit rate is therefore:
>
> ```promql
> sum(rate(sf2_turn_outcomes_total{result="replayed"}[$__rate_interval]))
>   / sum(rate(sf2_turn_outcomes_total{result=~"replayed|completed"}[$__rate_interval]))
> ```
>
> Redis is still used, but only for **locks** (turn and TTS) and the **audio index**.
> Locks are a cost optimisation, not a correctness mechanism: correctness comes from
> the Postgres `UNIQUE (game_id, turn_number)` constraint, so a down Redis **fails
> open** and the turn still runs. Those events are counted as
> `sf2_redis_fail_open_total{operation}`.
>
> Audio caching is real and is tracked by `sf2_audio_requests_total{result}` — see §12.

*Original plan, for reference only:*

```python
from prometheus_client import Counter

cache_hits = Counter("redis_cache_hits_total", "Cache hits", ["cache_type"])
cache_misses = Counter("redis_cache_misses_total", "Cache misses", ["cache_type"])

def get_cached_turn(cache_key: str) -> dict | None:
    cached = redis_client.get(cache_key)
    if cached:
        cache_hits.labels(cache_type="story_turn").inc()
        return json.loads(cached)
    cache_misses.labels(cache_type="story_turn").inc()
    return None
```

---

## 11. Pinecone Vector Database

### Index Configuration

```python
# One Pinecone index for all genres
# Metadata filtering separates genres and tiers

import pinecone

pc = pinecone.Pinecone(api_key=PINECONE_API_KEY)

# Create index (run once on setup)
pc.create_index(
    name="storyforge-lore",
    dimension=1536,          # OpenAI text-embedding-3-small dimension
    metric="cosine",
    spec=pinecone.ServerlessSpec(cloud="aws", region="us-east-1")
)

index = pc.Index("storyforge-lore")
```

### Lore Document Structure

Each document chunk stored in Pinecone has this metadata:

```python
{
    "id": "cyberpunk_corporations_001",
    "values": [0.12, 0.87, ...],   # 1536-dimensional vector
    "metadata": {
        "text": "MegaCorp controls 80% of Neo-Tokyo's power grid...",
        "genre": "cyberpunk",
        "document": "corporations",
        "tier_required": "free",   # 'free' or 'premium'
        "chunk_index": 1           # which chunk of the document
    }
}
```

### Lore Documents to Write (Starter Set)

For each genre write 3-5 source documents and chunk them into ~200 word segments.

**Cyberpunk (free tier):**
- `corporations.txt` — the major corporations, their power, their rivalries
- `city_layout.txt` — districts, atmosphere, rules of the city
- `technology.txt` — what tech exists, what it costs, who has access

**Fantasy (free tier):**
- `magic_system.txt` — how magic works, its rules and costs
- `world_geography.txt` — kingdoms, regions, major landmarks
- `creatures.txt` — creatures that exist and their nature

**Horror (premium tier):**
- `entities.txt` — the nature of what haunts this world
- `rules_of_survival.txt` — what keeps people safe (and what doesn't)
- `history.txt` — what happened before the story begins

---

## 12. Observability — Prometheus & Grafana

> **Status: built and verified (Phase 7).** This section documents what the system
> actually does. The original plan is preserved in *Divergences from the original
> plan* below, with the reasoning for each change — several of them matter more than
> the code.

### Conventions (enforced, not aspirational)

- Metric prefix is `sf2_`; base units in the name (`_seconds`, `_usd`); counters end
  in `_total`. A gauge never ends in `_total`.
- **Never label by `game_id`, `user_id`, `turn_id` or any unbounded value.** Labels
  are small fixed sets. The HTTP metric labels by *route template*
  (`/games/{game_id}/turn`), never the literal path.
- **Pre-create every label combination at import.** Otherwise `rate()` returns nothing
  and ratio panels stay blank until the first event of each kind.
- Metrics live in each service's own `metrics.py` as process-global singletons;
  defining one twice raises `Duplicated timeseries`.
- Each service exposes its own `/metrics`; Prometheus scrapes each separately by
  **compose service name and container port**, never `localhost`.
- `PROMETHEUS_DISABLE_CREATED_SERIES=True` in the compose environment of every service
  that exposes metrics.
- Any value that becomes a label is validated against a fixed set first
  (`normalize_tier()`), so a junk value from a caller collapses to `"unknown"` instead
  of minting a series.

### Metrics Defined

**`gateway/metrics.py`**

```python
sf2_turns_submitted_total                                  # counter, no labels
sf2_agent_call_duration_seconds{agent, outcome}            # histogram
    buckets: 0.05 0.1 0.25 0.5 1 2 4 8 15 30 60
sf2_turn_outcomes_total{result}                            # counter
    result: completed | replayed | lock_busy | conflict | failed
            | not_found | already_ended
sf2_active_games                                           # GAUGE (no _total)
sf2_story_endings_total{ending_type}                       # progress_100 | turn_limit | unknown
sf2_dependency_calls_total{dependency}
sf2_dependency_errors_total{dependency, policy}            # policy: essential | best_effort
sf2_redis_fail_open_total{operation}
sf2_http_*{handler, method, status}                        # prometheus-fastapi-instrumentator
```

Helpers: `timed_node(agent)` decorator, `dependency(name)` async context manager,
`DEPENDENCY_POLICIES` map. `gateway/metrics_refresh.py` holds the background gauge
refresher.

**`mcp_servers/{story,knowledge}_tools/metrics.py`**

```python
sf2_llm_tokens_total{tool, model, kind, user_tier}         # kind: prompt | completion
sf2_llm_cost_usd_total{tool, model, user_tier}
sf2_progress_delta_clamped_total{direction}                # story_tools only; low | high
```

**`mcp_servers/audio_tools/metrics.py`**

```python
sf2_tts_calls_total{model, user_tier}
sf2_tts_input_chars_total{model, user_tier}
sf2_tts_cost_usd_estimated_total{model, user_tier}         # chars/900min x $0.015/min
sf2_audio_requests_total{result}                           # hit | hit_file | hit_after_lock
                                                           # | waited | generated
sf2_redis_fail_open_total{operation}
```

`character_tools` has **no metrics by design**: it makes no OpenAI calls (DB only).

### Divergences from the original plan, and why

| Planned | Built | Why |
|---|---|---|
| `storyforge_*` prefix, metrics in `gateway/services/metrics.py` | `sf2_*`, `gateway/metrics.py` | Shorter prefix; metrics are not a service |
| Scrape the **4 agent services** | Scrape **api + 3 MCP servers**; agents not scraped at all | Agent latency is measured gateway-side in the LangGraph node, so one observation covers the whole cost the user feels: A2A hop + agent + MCP + OpenAI. Scraping the agents would measure a strict subset and need stitching |
| `openai_tokens{agent_name, user_tier, model}` in the gateway | `sf2_llm_tokens_total{tool, model, kind, user_tier}` in the MCP servers, plus a separate `sf2_llm_cost_usd_total` | Token counts only exist where the OpenAI response lands, which is the tool, not the agent. `tool` is more precise than `agent_name` (one agent calls several tools). Cost is recorded **at call time in USD** so a later price change never rewrites history |
| `agent_latency{agent_name}` | `{agent, outcome}` | Without `outcome` you cannot separate a fast success from a fast failure |
| `cache_hits` / `cache_misses{cache_type}` | `sf2_turn_outcomes_total{result}` + `sf2_audio_requests_total{result}` | There is no Redis story-turn cache. The Phase 6 **idempotent replay is** the story-turn cache: it serves the committed turn from Postgres without calling OpenAI. Hit rate is `replayed / (replayed + completed)`. See §10 |
| `active_games_total` (Gauge) | `sf2_active_games` | A gauge must not end in `_total` |
| Active games inc/dec'd in routes | Counted from Postgres by a background task | An inc/dec gauge drifts on restart, is arbitrary across workers, and still *looks* authoritative while lying. Verified: after a cold boot the gauge read the true 14 immediately; inc/dec would have read 0 |
| `hallucination_events` counter | **Not built** | Needs a detection design first. Backlog |
| "Build these panels in Grafana once Prometheus is running" | Provisioned from git | A hand-built dashboard is not reproducible. Datasource carries a fixed `uid` (`sf2-prometheus`) so the dashboard JSON can reference it; `editable: false` + `allowUiUpdates: false` so the UI cannot drift from the file |
| — | `policy` label (`essential` / `best_effort`) | See *Why error rate needs its own counter* below |

`/metrics` on the gateway is a **route, not a `make_asgi_app()` mount**: a mount answers
`/metrics` with a 307 redirect to `/metrics/`, which Prometheus does not follow. The
FastAPI instrumentator is attached with `.instrument(app)` and **never** `.expose()` —
it registers into the same default `prometheus_client` REGISTRY the route already
reads, so `.expose()` would add a second route on the same path, and FastAPI silently
serves whichever registered first.

### Why error rate needs its own counter

Best-effort callers catch, log and continue, so `timed_node()` records
`outcome="ok"` even when the dependency failed. Proven by stopping `world-builder` and
playing a turn:

```
sf2_dependency_errors_total{world_builder, best_effort}      1   <- caught
sf2_agent_call_duration_seconds_count{world_builder, ok}     2   <- "healthy"
sf2_agent_call_duration_seconds_count{world_builder, error}  0
sf2_turn_outcomes_total{completed}                           2   <- turn succeeded
```

A completely dead best-effort dependency reads as 100% healthy on the latency panel
**and** as a successful turn. So errors are counted inside *every* `except`, including
the ones that log and continue. `policy` is derived from one central
`DEPENDENCY_POLICIES` map because the policy belongs to the **call site**, not the
dependency, and two sites must never disagree about the same dependency.

Redis is the one dependency counted with explicit increments rather than the
`dependency()` manager: `LockBusy` is raised from inside that block and is a *normal*
outcome (a duplicate submit), so the manager would score every duplicate as a Redis
failure. Verified: 3 concurrent identical submits gave 2 `lock_busy` with
`dependency_errors{redis}` at 0.

### prometheus.yml

```yaml
global:
  scrape_interval: 15s
  evaluation_interval: 15s

scrape_configs:
  - job_name: api              # targets: ["api:8000"]
  - job_name: story-tools      # targets: ["story-tools:9001"]
  - job_name: knowledge-tools  # targets: ["knowledge-tools:9002"]
  - job_name: audio-tools      # targets: ["audio-tools:9004"]
```

Validate after every change — Prometheus must also be restarted:

```bash
docker compose run --rm --entrypoint promtool prometheus check config /etc/prometheus/prometheus.yml
```

### Grafana — provisioned from git

```
monitoring/grafana/provisioning/datasources/prometheus.yml   # uid: sf2-prometheus, isDefault
monitoring/grafana/provisioning/dashboards/dashboards.yml    # file provider -> /etc/grafana/dashboards
monitoring/grafana/provisioning/alerting/.gitkeep            # empty; Grafana ERRORs without it
monitoring/grafana/provisioning/plugins/.gitkeep             # empty; same reason
monitoring/grafana/dashboards/storyforge.json                # uid: sf2-overview, 14 panels
```

The datasource sets `jsonData.timeInterval: 15s` to match `scrape_interval`; that is
what makes `$__rate_interval` resolve to a window wide enough to contain samples.
Dashboards mount at `/etc/grafana/dashboards`, deliberately **not** under
`/var/lib/grafana`, which is the named data volume.

### Grafana Dashboard Panels

All six required panels, plus supporting ones. Use `$__rate_interval` for rates.

1. **Agent latency p50 + p95**, one line per agent — which agent is the bottleneck
   `histogram_quantile(0.95, sum by (agent, le) (rate(sf2_agent_call_duration_seconds_bucket[$__rate_interval])))`
2. **Token cost per tier** ($/hour), plus a second query for TTS estimated cost
   `sum by (user_tier) (rate(sf2_llm_cost_usd_total[$__rate_interval])) * 3600`
3. **Cache hit rate**, two series: story turns `replayed / (replayed + completed)`, and
   audio (every `sf2_audio_requests_total` result except `generated`, over total)
4. **Active games right now** — stat on `max(sf2_active_games)` (**`max()`, not `sum()`**:
   with >1 replica each reports the same absolute number)
5. **Story endings per hour** by type
   `sum by (ending_type) (increase(sf2_story_endings_total[1h]))`
6. **Error rate per dependency**, `essential` and `best_effort` distinguishable
   `rate(errors) / on(dependency) group_left() rate(calls)`

Supporting: turn outcomes, Redis fail-open events, HTTP requests by status, TTS
estimated spend, total spend, turns submitted, tokens/min by tool, `progress_delta`
clamps.

A ratio panel shows a **gap**, not zero, when there were no calls in the window
(0/0 is undefined). That is deliberate: a 0% hit rate during idle would be a lie.

### Invariants worth asserting

- `sum(sf2_turn_outcomes_total) == sf2_turns_submitted_total`, always. Every branch
  reaching the handler body is counted exactly once. 422s are rejected by pydantic
  *before* the body runs, so they increment neither and the identity survives. A drift
  means a dropped increment, not a new failure mode.
- `sf2_active_games` must equal `SELECT count(*) FROM games WHERE status='active'`.
- One healthy turn = 4 `sf2_dependency_calls_total` agent increments + 2 Redis
  (lock acquire + release).

### Known gaps and untested paths

- **`hallucination_events` is not built** — needs a detection design.
- **Pinecone read units are not counted.** The OpenAI half of a turn's embedding cost
  *is* visible per tier (`tool="search_lore"`), but Pinecone's own billing is not.
- **`narrative_director`'s internal planner failure is invisible.** `gather_lore()`
  catches, logs and continues with baseline lore *inside the agent*, and agents are
  deliberately not scraped. Covering it means either scraping the agents (reversing a
  deliberate decision) or returning a degradation flag through the A2A artifact.
- **The gauge refresher's Postgres failure is silent** — it logs and keeps the last
  value, but no dependency counter covers it.
- **Never exercised** (each needs a race that cannot be forced on demand):
  `sf2_audio_requests_total{result="hit_after_lock"}`, and the
  `turn_lock_release` / `audio_index` / `audio_release` fail-open operations.
- **Stale series survive a label change.** Panels showed a `(no labels)` and a
  `tool="embed_text"` series for a while — real history from before `user_tier` was
  added and before that label was split. They age out with retention.
- **`get_cached_audio` in audio_tools is dead code** — the gateway never calls it.

### Bugs this phase found (and what they teach)

1. **A decorator silently bound to the wrong function.** `@timed_node("character_director")`
   sat above `commit` with blank lines between, so Python applied it to `commit`. The
   histogram published DB-transaction latency under `agent="character_director"` and
   the real memory path was never timed — which looked exactly like "that agent is
   suspiciously fast". Python allows blank lines between a decorator and its target;
   `py_compile` cannot catch this and neither can a casual read.
2. **`progress_delta` was never bounded below.** `ending_evaluator` clamped only the
   upper bound, so a model returning 0 pinned progress at 0 forever: `progress_100`
   became unreachable and a game could only ever end on `turn_limit`. Measured across
   the existing data: **20 of 81 turns (24.7%) were below `PROGRESS_MIN`, 15 exactly
   zero**, going back a month. Fixed at both layers — the tool clamps what its own
   prompt asked for, and `ending_evaluator` gained `MIN_DELTA` because it receives the
   number across an A2A hop and a trust boundary that checks one end of a range is not
   checking the range. The clamp is **counted**, because clamping silently is masking.
3. **A false invariant is worse than no invariant.** The first version of
   `sf2_turn_outcomes_total` omitted the 404 and 400 branches while
   `sf2_turns_submitted_total` counted them, so the documented identity held only when
   a test happened to contain no 404s. Fixed by making it true, not by documenting the
   exception.
4. **An unexpected `users.tier` value 502s every turn** — see §5.

## 13. Frontend — Next.js

### Page Structure

```
app/
├── page.tsx                    # Landing page (login/register CTAs)
├── login/page.tsx              # Login form
├── register/page.tsx           # Registration form
├── dashboard/page.tsx          # User dashboard (active games, past stories)
├── play/
│   ├── new/page.tsx            # Genre selection, story title input
│   └── [game_id]/page.tsx      # Main story interface
└── admin/
    └── page.tsx                # Admin panel (upload lore, view Grafana)
```

### Main Story Interface — Key UI Elements

```
┌─────────────────────────────────────┐
│  StoryForge 2.0      [Progress: 45%]│
├─────────────────────────────────────┤
│                                     │
│  [Story segment text appears here,  │
│   streaming in word by word]        │
│                                     │
│  ─────────────────────────────────  │
│                                     │
│  [🔊 Listen] (premium only)         │
│                                     │
├─────────────────────────────────────┤
│  What do you do?                    │
│                                     │
│  [Choice 1 button]                  │
│  [Choice 2 button]                  │
│  [Choice 3 button]                  │
└─────────────────────────────────────┘
```

### Frontend Auth — JWT Handling

```typescript
// lib/auth.ts

export async function login(email: string, password: string) {
    const response = await fetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
        headers: { "Content-Type": "application/json" }
    });
    
    const data = await response.json();
    
    // Store JWT in httpOnly cookie via Next.js API route
    // Never store JWT in localStorage
    return data;
}

export function getAuthHeader() {
    // Read from cookie
    const token = getCookie("access_token");
    return token ? { Authorization: `Bearer ${token}` } : {};
}
```

### Story Streaming

Use Server-Sent Events (SSE) to stream story text word by word for a dramatic reading effect:

```typescript
// app/play/[game_id]/page.tsx

async function submitChoice(choice: string) {
    const eventSource = new EventSource(
        `/api/games/${gameId}/turn/stream?choice=${encodeURIComponent(choice)}`
    );
    
    eventSource.onmessage = (event) => {
        const data = JSON.parse(event.data);
        if (data.type === "word") {
            setStoryText(prev => prev + " " + data.word);
        } else if (data.type === "complete") {
            setChoices(data.choices);
            setProgress(data.progress);
            eventSource.close();
        }
    };
}
```

---

## 14. Docker Setup

### docker-compose.yml

```yaml
version: '3.8'

services:

  # ── Core Infrastructure ──────────────────────────────────────

  db:
    image: postgres:16-alpine
    environment:
      POSTGRES_DB: storyforge
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    volumes:
      - postgres_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres"]
      interval: 5s
      timeout: 5s
      retries: 5

  redis:
    image: redis:7-alpine
    command: redis-server --requirepass ${REDIS_PASSWORD}
    volumes:
      - redis_data:/data

  # ── API Gateway ──────────────────────────────────────────────

  api:
    build: ./gateway
    ports:
      - "8000:8000"
    environment:
      - DATABASE_URL=postgresql://postgres:${POSTGRES_PASSWORD}@db:5432/storyforge
      - REDIS_URL=redis://:${REDIS_PASSWORD}@redis:6379
      - JWT_SECRET=${JWT_SECRET}
      - OPENAI_API_KEY=${OPENAI_API_KEY}
    depends_on:
      db:
        condition: service_healthy
      redis:
        condition: service_started

  # ── A2A Agent Services ───────────────────────────────────────

  world-builder:
    build: ./agents/world_builder
    ports:
      - "8001:8001"
    environment:
      - OPENAI_API_KEY=${OPENAI_API_KEY}
      - PINECONE_API_KEY=${PINECONE_API_KEY}

  character-director:
    build: ./agents/character_director
    ports:
      - "8002:8002"
    environment:
      - DATABASE_URL=postgresql://postgres:${POSTGRES_PASSWORD}@db:5432/storyforge
      - OPENAI_API_KEY=${OPENAI_API_KEY}

  narrative-director:
    build: ./agents/narrative_director
    ports:
      - "8003:8003"
    environment:
      - OPENAI_API_KEY=${OPENAI_API_KEY}
      - PINECONE_API_KEY=${PINECONE_API_KEY}

  ending-evaluator:
    build: ./agents/ending_evaluator
    ports:
      - "8004:8004"
    environment:
      - DATABASE_URL=postgresql://postgres:${POSTGRES_PASSWORD}@db:5432/storyforge
      - OPENAI_API_KEY=${OPENAI_API_KEY}

  # ── MCP Servers ──────────────────────────────────────────────

  story-tools:
    build: ./mcp_servers/story_tools
    ports:
      - "9001:9001"
    environment:
      - OPENAI_API_KEY=${OPENAI_API_KEY}

  knowledge-tools:
    build: ./mcp_servers/knowledge_tools
    ports:
      - "9002:9002"
    environment:
      - OPENAI_API_KEY=${OPENAI_API_KEY}
      - PINECONE_API_KEY=${PINECONE_API_KEY}
      - PINECONE_INDEX=${PINECONE_INDEX}

  character-tools:
    build: ./mcp_servers/character_tools
    ports:
      - "9003:9003"
    environment:
      - DATABASE_URL=postgresql://postgres:${POSTGRES_PASSWORD}@db:5432/storyforge

  audio-tools:
    build: ./mcp_servers/audio_tools
    ports:
      - "9004:9004"
    environment:
      - OPENAI_API_KEY=${OPENAI_API_KEY}
      - REDIS_URL=redis://:${REDIS_PASSWORD}@redis:6379

  # ── Frontend ─────────────────────────────────────────────────

  frontend:
    build: ./frontend
    ports:
      - "3000:3000"
    environment:
      - NEXT_PUBLIC_API_URL=http://localhost:8000

  # ── Observability ─────────────────────────────────────────────

  prometheus:
    image: prom/prometheus:latest
    ports:
      - "9090:9090"
    volumes:
      - ./monitoring/prometheus.yml:/etc/prometheus/prometheus.yml
      - prometheus_data:/prometheus

  grafana:
    image: grafana/grafana:latest
    ports:
      - "3001:3000"
    environment:
      - GF_SECURITY_ADMIN_PASSWORD=${GRAFANA_PASSWORD}
    volumes:
      - grafana_data:/var/lib/grafana
      - ./monitoring/grafana/dashboards:/etc/grafana/provisioning/dashboards
    depends_on:
      - prometheus

volumes:
  postgres_data:
  redis_data:
  prometheus_data:
  grafana_data:
```

### Starting the Full System

```bash
# Start everything
docker-compose up --build

# Start in background
docker-compose up --build -d

# View logs for a specific service
docker-compose logs -f narrative-director

# Stop everything
docker-compose down

# Stop and delete all data (nuclear option)
docker-compose down -v
```

---

## 15. Folder Structure

```
storyforge2/
│
├── gateway/                          # FastAPI API Gateway
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── main.py
│   ├── config.py                     # Settings from env vars
│   ├── database.py                   # PostgreSQL connection pool
│   ├── redis_client.py               # Redis connection
│   ├── middleware/
│   │   ├── auth.py                   # JWT verification
│   │   └── rbac.py                   # Tier enforcement
│   ├── routers/
│   │   ├── auth.py                   # /auth/register /auth/login /auth/refresh
│   │   ├── games.py                  # /games/new /games/{id}/turn
│   │   ├── genres.py                 # /genres
│   │   ├── narration.py              # /narrate/{turn_id}
│   │   └── admin.py                  # /admin/upload-lore /admin/genres
│   ├── orchestrator/
│   │   ├── graph.py                  # LangGraph assembly and execution
│   │   └── state.py                  # StoryState TypedDict
│   ├── models/
│   │   ├── user.py                   # Pydantic request/response models
│   │   ├── game.py
│   │   └── turn.py
│   └── services/
│       ├── metrics.py                # Prometheus metric definitions
│       └── cache.py                  # Redis cache helpers
│
├── agents/                           # A2A Agent Services
│   ├── world_builder/
│   │   ├── Dockerfile
│   │   ├── requirements.txt
│   │   ├── main.py                   # FastAPI + /a2a endpoint
│   │   └── agent.py                  # World Builder logic
│   ├── character_director/
│   │   ├── Dockerfile
│   │   ├── requirements.txt
│   │   ├── main.py
│   │   └── agent.py
│   ├── narrative_director/
│   │   ├── Dockerfile
│   │   ├── requirements.txt
│   │   ├── main.py
│   │   └── agent.py
│   └── ending_evaluator/
│       ├── Dockerfile
│       ├── requirements.txt
│       ├── main.py
│       └── agent.py
│
├── mcp_servers/                      # MCP Tool Servers
│   ├── story_tools/
│   │   ├── Dockerfile
│   │   ├── requirements.txt
│   │   └── main.py                   # generate_story, generate_ending, check_ending
│   ├── knowledge_tools/
│   │   ├── Dockerfile
│   │   ├── requirements.txt
│   │   └── main.py                   # search_lore, embed_text, upload_lore
│   ├── character_tools/
│   │   ├── Dockerfile
│   │   ├── requirements.txt
│   │   └── main.py                   # get_characters, update_characters, get_world_facts
│   └── audio_tools/
│       ├── Dockerfile
│       ├── requirements.txt
│       └── main.py                   # generate_narration, get_cached_audio
│
├── frontend/                         # Next.js Frontend
│   ├── Dockerfile
│   ├── package.json
│   ├── tailwind.config.ts
│   ├── app/
│   │   ├── layout.tsx
│   │   ├── page.tsx                  # Landing page
│   │   ├── login/page.tsx
│   │   ├── register/page.tsx
│   │   ├── dashboard/page.tsx
│   │   ├── play/
│   │   │   ├── new/page.tsx
│   │   │   └── [game_id]/page.tsx    # Main story interface
│   │   └── admin/page.tsx
│   ├── components/
│   │   ├── StoryDisplay.tsx
│   │   ├── ChoiceButtons.tsx
│   │   ├── ProgressBar.tsx
│   │   └── AudioPlayer.tsx
│   └── lib/
│       ├── auth.ts
│       └── api.ts
│
├── lore/                             # Source lore documents (before embedding)
│   ├── cyberpunk/
│   │   ├── corporations.txt
│   │   ├── city_layout.txt
│   │   └── technology.txt
│   ├── fantasy/
│   │   ├── magic_system.txt
│   │   ├── world_geography.txt
│   │   └── creatures.txt
│   └── horror/
│       ├── entities.txt
│       ├── rules_of_survival.txt
│       └── history.txt
│
├── scripts/
│   ├── seed_genres.py                # Seeds genres table on first deploy
│   ├── embed_lore.py                 # Reads lore/ folder and uploads to Pinecone
│   └── create_tables.py             # Runs SQL schema creation
│
├── monitoring/
│   ├── prometheus.yml
│   └── grafana/
│       └── dashboards/
│           └── storyforge.json       # Grafana dashboard config
│
├── docker-compose.yml
├── .env.example                      # Template for environment variables
├── .gitignore
└── README.md
```

---

## 16. Build Order — Week by Week

Given 5-8 hours per week. Do not skip phases. Each phase builds on the last.

### Phase 1 — Foundation (Weeks 1-3)

**Goal:** PostgreSQL running, FastAPI gateway responding, auth working, Docker basics understood.

- Set up project folder structure exactly as defined in Section 15
- Write and run the database schema SQL (Section 4)
- Write `gateway/main.py` with a health check route only
- Write `gateway/routers/auth.py` — register and login endpoints
- Implement JWT token generation and verification
- Implement bcrypt password hashing
- Write `gateway/middleware/auth.py` — JWT verification middleware
- Write `gateway/middleware/rbac.py` — tier enforcement decorator
- Get PostgreSQL and Redis running in Docker via docker-compose
- Write a simple `scripts/seed_genres.py` to seed the genres table
- Test everything with Postman or httpie

**Phase 1 done when:** You can register a user, log in, get a JWT, and make an authenticated request.

---

### Phase 2 — Single Agent Story Loop (Weeks 4-5)

**Goal:** One working story loop end to end. No A2A yet, no MCP yet. Just prove the concept works.

- Write `gateway/orchestrator/state.py` — the StoryState TypedDict
- Write a single async function that calls OpenAI GPT-4o directly and returns a story segment
- Write `gateway/routers/games.py` — create game route and submit turn route
- Wire the story function into the turn route
- Save turns to PostgreSQL
- Test a full story loop: create game → submit choice → get story → submit choice → get story

**Phase 2 done when:** You can play a full story through the API (no frontend yet).

---

### Phase 3 — MCP Servers (Weeks 6-7)

**Goal:** All four MCP servers built and working. Agents will use them instead of calling APIs directly.

- Build `mcp_servers/story_tools/main.py` — implement `generate_story`, `generate_ending`, `check_ending`
- Build `mcp_servers/knowledge_tools/main.py` — implement `search_lore`, `embed_text`, `upload_lore` (Pinecone not connected yet, stub it)
- Build `mcp_servers/character_tools/main.py` — implement `get_characters`, `update_characters`, `get_world_facts`, `update_world_facts`
- Build `mcp_servers/audio_tools/main.py` — implement `generate_narration`, `get_cached_audio`
- Refactor the story function from Phase 2 to call `generate_story` via the story_tools MCP server
- Add all MCP servers to docker-compose
- Test each MCP server independently

**Phase 3 done when:** Story generation flows through MCP servers instead of direct API calls.

---

### Phase 4 — A2A Agents (Weeks 8-9)

**Goal:** All four agents running as independent A2A services. LangGraph orchestrating them.

- Build `agents/narrative_director/main.py` and `agent.py` — first agent, calls story_tools MCP
- Test the Narrative Director A2A service independently
- Build remaining three agents: world_builder, character_director, ending_evaluator
- Build `gateway/orchestrator/graph.py` — assemble the LangGraph pipeline
- Replace the direct story function call in the turn route with `story_graph.ainvoke()`
- Add all agents to docker-compose
- Test the full pipeline end to end

**Phase 4 done when:** All four agents run independently. LangGraph calls them via A2A. Full story loop works through the complete pipeline.

---

### Phase 5 — Pinecone RAG (Weeks 10-11)

**Goal:** Lore documents embedded in Pinecone. World Builder retrieves relevant lore before each turn.

- Set up Pinecone account and create index (see Section 11)
- Write lore documents for 3 genres (see Section 11 for starter set)
- Write `scripts/embed_lore.py` — reads lore files, chunks them, embeds, uploads to Pinecone
- Connect `knowledge_tools` MCP server to real Pinecone
- Test lore retrieval for each genre
- Verify RBAC filter works: free users cannot retrieve premium-tier lore

**Phase 5 done when:** Stories reference actual lore from the uploaded documents. World Builder agent returns real retrieved chunks.

---

### Phase 6 — Redis Caching (Weeks 12-13)

**Goal:** Story segments and audio cached in Redis. TTS working for premium users.

- Implement story segment caching in the turn route (see Section 10)
- Implement TTS narration via `audio_tools` MCP server
- Implement audio caching in Redis
- Add RBAC check on the narration route (premium only)
- Write the `gateway/routers/narration.py` route
- Test cache hit and miss behavior

**Phase 6 done when:** Cache hits visible in logs. Premium users can request audio for any turn. Audio does not regenerate on second request.

---

### Phase 7 — Observability (Weeks 14-15) — COMPLETE

**Goal:** Prometheus collecting metrics from every service that does meaningful work.
Grafana dashboard live and provisioned from git.

- [x] Prometheus instrumentation on the API gateway (see Section 12)
- [x] Per-agent latency in the LangGraph node functions, with an `outcome` label
- [x] Token + USD cost counters in story-tools and knowledge-tools, labelled by
      `user_tier` carried from the JWT
- [x] TTS cost/outcome counters in audio-tools
- [x] Turn outcome counters; **the idempotent replay is the story-turn cache**, not a
      Redis cache (see §10)
- [x] `sf2_active_games` gauge, counted from Postgres by a background refresher
- [x] `sf2_story_endings_total{ending_type}`, incremented on real commit only
- [x] **Dependency call/error counters with an `essential`/`best_effort` policy label**
      — the panel the latency chart cannot give you (see §12)
- [x] Per-route HTTP metrics, reusing the existing `/metrics` route
- [x] `monitoring/prometheus.yml` — api + 3 MCP servers (agents deliberately not
      scraped)
- [x] Grafana datasource **and** dashboard provisioned from git, pinned image
- [x] 14 panels, all six required ones plus supporting

**Phase 7 done when:** the Grafana dashboard shows live data for agent latency p50/p95
per agent, token cost per tier, cache hit rate (story + audio), active games, story
endings by type, and error rate per dependency — with **no panel showing "No data"**.

**Verified:** all 14 panels returned data when every panel's PromQL was replayed
through Grafana's own datasource proxy. Failure paths were *injected*, not assumed:
`world-builder` stopped (turn still succeeded, best-effort error counted while the
latency panel still read `ok`), `narrative-director` stopped (502 corroborated across
four independent metrics), `redis` stopped (fail-open, turn still 200), concurrent
duplicate submits, stale `turn_number`, final-turn replay (no double-counted ending),
and a cold boot of the whole stack from the committed compose file.

Three bugs were found and fixed along the way, two of them pre-existing; see
*Bugs this phase found* in §12 and the defect in §5.

---

### Phase 8 — Frontend (Weeks 16-17)

**Goal:** Next.js frontend working. Full user experience end to end.

- Set up Next.js 14 project with Tailwind CSS
- Build landing page with login/register CTAs
- Build login and register pages
- Build dashboard page — list active games and completed stories
- Build new game page — genre selection and title input
- Build main story page — story display, choice buttons, progress bar, audio player
- Build admin page — lore upload form and Grafana embed
- Implement JWT storage and auth header injection
- Implement story text streaming (SSE)

**Phase 8 done when:** Full user experience works in the browser. You can play a complete story from login to ending.

---

### Phase 9 — Polish and Deploy (Weeks 18-19)

**Goal:** Deployed to AWS. Domain configured. README complete.

- Write comprehensive `README.md` with architecture diagram, setup instructions, and demo screenshots
- Final docker-compose review — ensure all services start cleanly with `docker-compose up --build`
- Deploy to AWS Elastic Beanstalk
- Configure `whimsywrite.hpnejatian.com` subdomain via Namecheap
- Set up AWS ACM certificate for HTTPS
- Seed production database with genres
- Upload lore documents to production Pinecone index
- Run full end-to-end test in production
- Draw and add architecture diagram to README (use draw.io or Excalidraw)

**Phase 9 done when:** Site is live at whimsywrite.hpnejatian.com, HTTPS working, full story playable in production.

---

## 17. Environment Variables

### .env.example

> **Note:** this file is specified here but **does not exist in the repo**, even though
> `.gitignore` already whitelists it (`!.env.example`). `.env` itself carries all of
> these, `GRAFANA_PASSWORD` included. Creating it is on the backlog.

```bash
# PostgreSQL
POSTGRES_PASSWORD=your_secure_password_here

# Redis
REDIS_PASSWORD=your_redis_password_here

# JWT
JWT_SECRET=your_very_long_random_secret_here
JWT_EXPIRY_HOURS=24

# OpenAI
OPENAI_API_KEY=sk-...

# Pinecone
PINECONE_API_KEY=your_pinecone_api_key
PINECONE_INDEX=storyforge-lore

# Grafana
GRAFANA_PASSWORD=your_grafana_password

# AWS (for deployment)
AWS_ACCESS_KEY_ID=your_key
AWS_SECRET_ACCESS_KEY=your_secret
AWS_REGION=us-east-1
```

Never commit `.env` to git. Add it to `.gitignore` immediately.

---

## 18. Deployment — AWS

### Deployment Architecture

```
Route 53 / Namecheap DNS
→ whimsywrite.hpnejatian.com
→ AWS Application Load Balancer
→ AWS Elastic Beanstalk (docker-compose multi-container)
→ Amazon RDS (PostgreSQL — replace local db container)
→ Amazon ElastiCache (Redis — replace local redis container)
→ Amazon S3 (audio file storage — replace local audio files)
```

### Production vs Development Differences

In production, replace the local database and Redis containers with managed AWS services:

- Local `db` container → Amazon RDS PostgreSQL
- Local `redis` container → Amazon ElastiCache Redis
- Local audio file storage → Amazon S3

Update environment variables to point to RDS and ElastiCache endpoints instead of container hostnames.

### Deployment Steps

```bash
# Initialize Elastic Beanstalk
eb init storyforge2 --platform docker --region us-east-1

# Create production environment
eb create storyforge2-prod

# Deploy updates
eb deploy

# View logs
eb logs
```

---

## Interview Answer

When asked to describe this project:

*"I built StoryForge 2.0 — a distributed multi-agent AI narrative engine where users play interactive branching stories. The system uses LangGraph for orchestration, A2A protocol so each of the four specialized agents runs as an independent service, and MCP servers to standardize tool access. The agents are a World Builder that does RAG over a Pinecone vector database for lore retrieval, a Character Director that maintains story consistency, a Narrative Director that generates the actual story content, and an Ending Evaluator. RBAC is enforced at the vector database layer so free users mathematically cannot retrieve premium lore regardless of prompt crafting. The whole system runs in Docker with Redis caching, PostgreSQL persistence, JWT auth, and a Prometheus and Grafana observability stack tracking per-agent latency and token costs in real time."*

---

*StoryForge 2.0 — Built by Hossein Nejatian*
