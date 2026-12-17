# gateway/routers/games.py
"""
Game routes. Phase 2: create a game, then play turns through it.
"""
import asyncio
import json
from typing import AsyncGenerator, Literal

import asyncpg
from fastapi import APIRouter, Depends, HTTPException
from sse_starlette.sse import EventSourceResponse
from gateway.database import get_pool
from gateway.middleware.auth import get_current_user, CurrentUser
from gateway.orchestrator.state import StoryState
from gateway.models.game import GameCreate, TurnSubmit
from gateway.models.game import GameSummary
import logging
from gateway.orchestrator.graph import story_graph
from uuid import UUID
from gateway.services.a2a_client import AGENT_ERROR_DETAIL
from gateway.services.locks import LockBusy, redis_lock
from gateway.services.sse import SSE_HEADERS
from gateway.metrics import LOCK_TURN, TURN_OUTCOMES, TURNS_SUBMITTED
from gateway.middleware.rbac import tier_allows
from gateway.models.game import GameCreate, TurnSubmit, GameSummary, GameDetail, GameCreated, TurnResult
# Must exceed the worst-case pipeline time. If a turn ever runs longer, the lock
# expires and a duplicate may start, and the UNIQUE constraint still protects the data.
TURN_LOCK_TTL_SECONDS = 120



logger = logging.getLogger(__name__)
router = APIRouter()

# Spec Section 5: concurrent ACTIVE games allowed per tier.
# admin is effectively unlimited; we use a large sentinel rather than
# special-casing None everywhere.
CONCURRENT_GAME_LIMIT = {"free": 1, "premium": 5, "admin": 9999}


@router.post("/new", response_model=GameCreated)
async def create_game(
    payload: GameCreate,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Create a new story session for the logged-in user.
    Checks the genre exists and the user's tier may play it, then enforces the
    per-tier concurrent active-game limit, then creates BOTH the game row and
    its companion agent_states row in one transaction.
    """
    pool = get_pool()

    async with pool.acquire() as conn:
        # --- Validate the genre first: "you can't pick this at all" is more
        # fundamental than "finish a game first", so it's the error the user should see ---
        genre = await conn.fetchrow(
            "SELECT id, name, tier_required FROM genres WHERE id = $1", payload.genre_id
        )
        if not genre:
            raise HTTPException(status_code=404, detail="Genre not found.")
        if not tier_allows(current_user.tier, genre["tier_required"]):
            raise HTTPException(
                status_code=403,
                detail=f"The {genre['name']} genre requires the {genre['tier_required']} tier.",
            )

        # --- Enforce concurrent-game limit ---
        limit = CONCURRENT_GAME_LIMIT.get(current_user.tier, 1)
        active_count = await conn.fetchval(
            "SELECT COUNT(*) FROM games WHERE user_id = $1 AND status = 'active'",
            current_user.id,
        )
        if active_count >= limit:
            # This sentence is shown to the player verbatim, so it follows the
            # interface's voice (DESIGN.md s10): what happened, then what to do.
            # No "game(s)": a machine plural in a sentence a person reads.
            stories = "story" if limit == 1 else "stories"
            raise HTTPException(
                status_code=403,
                detail=f"The {current_user.tier} tier allows {limit} active {stories} "
                       f"at a time. Finish one before starting another.",
            )

        # --- Create game + agent_states together, atomically ---

        # --- Create game + agent_states together, atomically ---
        # If the second insert fails, the transaction rolls back the first.
        # We never want a game with no agent_state to load on turn 1.
        async with conn.transaction():
            game = await conn.fetchrow(
                """
                INSERT INTO games (user_id, genre_id, title)
                VALUES ($1, $2, $3)
                RETURNING id, title, progress, status
                """,
                current_user.id, payload.genre_id, payload.title,
            )
            await conn.execute(
                "INSERT INTO agent_states (game_id) VALUES ($1)",
                game["id"],
            )

    return {
        "game_id": str(game["id"]),
        "title": game["title"],
        "genre": genre["name"],
        "progress": game["progress"],
        "status": game["status"],
    }

@router.get("", response_model=list[GameSummary])
async def list_games(
    status: Literal["active", "ended"] | None = None,
    current_user: CurrentUser = Depends(get_current_user),
):
    """List the current user's games, newest first. Optional ?status= filter."""
    query = """
        SELECT g.id, g.title, gen.name AS genre, g.progress, g.status, g.created_at,
               a.turn_count
        FROM games g
        JOIN genres gen ON gen.id = g.genre_id
        JOIN agent_states a ON a.game_id = g.id
        WHERE g.user_id = $1
          AND ($2::text IS NULL OR g.status = $2)
        ORDER BY g.created_at DESC
    """
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(query, current_user.id, status)

    return [{**dict(row), "id": str(row["id"])} for row in rows]
@router.get("/{game_id}", response_model=GameDetail)
async def get_game(
    game_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Full snapshot for rebuilding the story page: every turn so far, the current
    choices, and turn_count for the next submit. All reads run in one
    REPEATABLE READ transaction so they see the same moment: a turn committing
    mid-read can't give us progress from after it with turns from before it.
    """
    async with get_pool().acquire() as conn:
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            game = await conn.fetchrow(
                """
                SELECT g.id, g.title, ge.name AS genre, g.progress, g.status,
                       g.ending_type, g.ending_summary, g.created_at, a.turn_count
                FROM games g
                JOIN genres ge ON ge.id = g.genre_id
                JOIN agent_states a ON a.game_id = g.id
                WHERE g.id = $1 AND g.user_id = $2
                """,
                game_id, current_user.id,
            )
            if not game:
                # Same 404 for "doesn't exist" and "not yours" -- no enumeration.
                raise HTTPException(status_code=404, detail="Game not found.")

            turns = await conn.fetch(
                """
                SELECT id, turn_number, user_choice, story_segment, choices
                FROM turns WHERE game_id = $1
                ORDER BY turn_number
                """,
                game_id,
            )

    ended = game["status"] == "ended"
    # JSONB comes back from asyncpg as a string.
    choices = json.loads(turns[-1]["choices"]) if turns and not ended else []

    return {
        "id": str(game["id"]),
        "title": game["title"],
        "genre": game["genre"],
        "status": game["status"],
        "progress": game["progress"],
        "turn_count": game["turn_count"],
        "turns": [
            {
                "turn_id": str(t["id"]),
                "turn_number": t["turn_number"],
                "user_choice": t["user_choice"],
                "story_segment": t["story_segment"],
            }
            for t in turns
        ],
        "choices": choices,
        "ending_type": game["ending_type"],
        "ending_summary": game["ending_summary"],
        "created_at": game["created_at"],
    }
def _turn_response(*, turn_id, story_segment, choices, progress,
                   should_end, ending_type, ending_summary) -> dict:
    """One response shape for live turns and replays, so a client can't tell them apart."""
    return {
        "turn_id": turn_id,
        "story_segment": story_segment,
        "choices": [] if should_end else choices,
        "progress": progress,
        "should_end": should_end,
        "ending_type": ending_type,
        "ending_summary": ending_summary,
    }


def _conflict(message: str, turn_count: int, result: str) -> HTTPException:
    # turn_count lets the client resync: the next valid submit is turn_count + 1.
    # `result` is required so no 409 branch can be added without being counted.
    TURN_OUTCOMES.labels(result).inc()
    return HTTPException(status_code=409, detail={"error": message, "turn_count": turn_count})


async def _prepare_turn(
    game_id: UUID,
    payload: TurnSubmit,
    current_user: CurrentUser,
) -> tuple[dict | None, StoryState | None, int]:
    """Every check a turn must pass before any money is spent, shared by the JSON
    and streaming endpoints so the two can never disagree about what is legal.

    Returns (replay_response, state, turn_count) with exactly one of the first two
    set: a replay is already committed and needs no graph run, otherwise `state` is
    ready to hand to it. Raises the same HTTPException either caller would have
    raised itself -- 404, 409 or 400 -- and counts the same outcome.

    The database connection is released before returning: it must never be held
    across the pipeline, which takes tens of seconds.
    """
    pool = get_pool()

    async with pool.acquire() as conn:
        game = await conn.fetchrow(
            """
            SELECT g.id, g.progress, g.status, g.ending_summary, g.ending_type,
                   ge.name AS genre_name
            FROM games g
            JOIN genres ge ON ge.id = g.genre_id
            WHERE g.id = $1 AND g.user_id = $2
            """,
            game_id, current_user.id,
        )
        if not game:
            # Same 404 for "doesn't exist" and "not yours" -- no enumeration.
            TURN_OUTCOMES.labels("not_found").inc()
            raise HTTPException(status_code=404, detail="Game not found.")

        agent_state = await conn.fetchrow(
            "SELECT world_facts, characters, turn_count FROM agent_states WHERE game_id = $1",
            game_id,
        )
        turn_count = agent_state["turn_count"]

        # --- Retry of the latest committed turn -> replay from Postgres, no OpenAI call. ---
        # Must run BEFORE the "ended" guard: a retried final turn should get its ending back, not a 400.
        if payload.turn_number == turn_count:
            last = await conn.fetchrow(
                """
                SELECT id, user_choice, story_segment, choices
                FROM turns WHERE game_id = $1 AND turn_number = $2
                """,
                game_id, turn_count,
            )
            # The opening turn stores NULL; the client sends "".
            if last and (last["user_choice"] or "") == payload.choice:
                logger.info("turn replay game=%s turn=%s", game_id, turn_count)
                TURN_OUTCOMES.labels("replayed").inc()
                replay = _turn_response(
                    turn_id=str(last["id"]),
                    story_segment=last["story_segment"],
                    choices=json.loads(last["choices"]),
                    progress=game["progress"],
                    should_end=game["status"] == "ended",
                    ending_type=game["ending_type"],
                    ending_summary=game["ending_summary"],
                )
                return replay, None, turn_count
            raise _conflict(
                f"Turn {turn_count} was already played with a different choice.",
                turn_count, "conflict",
            )

        if payload.turn_number != turn_count + 1:
            raise _conflict(
                f"Turn {payload.turn_number} is out of date; this game is on turn {turn_count}.",
                turn_count, "conflict",
            )

        if game["status"] == "ended":
            TURN_OUTCOMES.labels("already_ended").inc()
            raise HTTPException(status_code=400, detail="This story has already ended.")

        state: StoryState = {
            "user_choice": payload.choice,
            "genre": game["genre_name"],
            "user_tier": current_user.tier,
            "game_id": str(game_id),
            "world_facts": json.loads(agent_state["world_facts"]),
            "characters": json.loads(agent_state["characters"]),
            "turn_count": turn_count,
            "progress": game["progress"],
            "retrieved_lore": [],
            "story_segment": "",
            "choices": [],
            "progress_delta": 0,
            "should_end": False,
            "ending_summary": None,
            "turn_number": payload.turn_number,
            "turn_id": None,
            "ending_type": None,
        }
    # Connection released here -- never hold it during the slow pipeline.

    return None, state, turn_count


def _lock_key(game_id: UUID, turn_number: int) -> str:
    """Built only after _prepare_turn's ownership check, so a caller cannot create
    lock keys for games that aren't theirs."""
    return f"lock:turn:{game_id}:{turn_number}"


@router.post("/{game_id}/turn", response_model=TurnResult)
async def submit_turn(
    game_id: UUID,
    payload: TurnSubmit,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    The core loop, with optimistic concurrency on turn_number:
      turn_number == turn_count + 1 -> new turn (run the pipeline)
      turn_number == turn_count     -> retry: replay the committed turn if the choice matches
      anything else                 -> 409 (stale client)
    Postgres UNIQUE (game_id, turn_number) is the backstop for races between check and commit.

    The streaming endpoint below does the same thing through the same checks; this
    one stays because it is the documented contract, and what curl and tests use.
    """
    TURNS_SUBMITTED.inc()

    replay, state, turn_count = await _prepare_turn(game_id, payload, current_user)
    if replay is not None:
        return replay
    assert state is not None  # _prepare_turn returns exactly one of the two

    try:
        async with redis_lock(_lock_key(game_id, payload.turn_number), TURN_LOCK_TTL_SECONDS, LOCK_TURN):
            final = await story_graph.ainvoke(state)
    except LockBusy:
        # Duplicate submit while the first is still generating: fail fast, pay nothing.
        logger.info("turn lock busy (duplicate in flight) game=%s turn=%s", game_id, payload.turn_number)
        raise _conflict(
            "This turn is already being generated. Retry in a moment.",
            turn_count, "lock_busy",
        )
    except asyncpg.UniqueViolationError:
        # Another request committed this turn between our check and our commit.
        # The transaction rolled back, so nothing is corrupt; tell the client to resync.
        logger.info("turn conflict (lost race) game=%s turn=%s", game_id, payload.turn_number)
        raise _conflict(
            "This turn was just played by another request.",
            payload.turn_number, "conflict",
        )
    except Exception:
        # An essential agent failed: AgentError reaches the app handler as a 502.
        # Counted here and re-raised, so outcomes reconcile with submissions.
        TURN_OUTCOMES.labels("failed").inc()
        raise

    TURN_OUTCOMES.labels("completed").inc()
    return _turn_response(
        turn_id=final["turn_id"],
        story_segment=final["story_segment"],
        choices=final["choices"],
        progress=final["progress"],
        should_end=final["should_end"],
        ending_type=final["ending_type"],
        ending_summary=final["ending_summary"],
    )


# ---------- Streaming turn ----------

# A turn that has started is a turn that has been paid for, so it finishes even if
# the reader closes the tab. The graph therefore runs in a task of its own, and
# asyncio only holds a weak reference to a bare create_task(): without this set the
# garbage collector may cancel a half-finished turn.
_RUNNING_TURNS: set[asyncio.Task] = set()

# Internal queue markers, never sent to the client.
_STARTED = "__started__"
_BUSY = "__busy__"
_FINISHED = "__finished__"


async def _run_turn(state: StoryState, lock_key: str, turn_number: int,
                    queue: "asyncio.Queue[tuple[str, dict | None]]") -> None:
    """Run the pipeline, pushing events onto `queue`. Owns the lock for the whole
    run, which is why it cannot live in the request handler: that returns as soon
    as streaming begins, and the lock has to outlive it.

    Outcome counting stays exactly where it was for the JSON path, except lock_busy:
    the handler raises that one through _conflict(), so counting it here too would
    double it.
    """
    sent_segment = False
    try:
        async with redis_lock(lock_key, TURN_LOCK_TTL_SECONDS, LOCK_TURN):
            await queue.put((_STARTED, None))
            # custom -> the stage events instrumented_node writes; values -> a state
            # snapshot after each node.
            async for mode, payload in story_graph.astream(state, stream_mode=["custom", "values"]):
                if mode == "custom":
                    await queue.put(("stage", payload))
                    continue
                # The page goes out the moment commit has written it, identified by
                # turn_id appearing in the state -- NOT at the end of the graph.
                # character_director runs after commit and took 1.6s in testing;
                # holding finished, already-committed text behind memory work the
                # reader is not waiting on would delay the page for no reason. Its
                # "the characters stir" note simply arrives after the text.
                if not sent_segment and payload.get("turn_id"):
                    sent_segment = True
                    TURN_OUTCOMES.labels("completed").inc()
                    await queue.put(("segment", _turn_response(
                        turn_id=payload["turn_id"],
                        story_segment=payload["story_segment"],
                        choices=payload["choices"],
                        progress=payload["progress"],
                        should_end=payload["should_end"],
                        ending_type=payload["ending_type"],
                        ending_summary=payload["ending_summary"],
                    )))
            if not sent_segment:  # the graph cannot finish without committing
                raise RuntimeError("graph produced no committed turn")
    except LockBusy:
        await queue.put((_BUSY, None))
    except asyncpg.UniqueViolationError:
        logger.info("turn conflict (lost race) game=%s turn=%s", state["game_id"], turn_number)
        TURN_OUTCOMES.labels("conflict").inc()
        await queue.put(("error", {
            "status": 409,
            "detail": {"error": "This turn was just played by another request.",
                       "turn_count": turn_number},
        }))
    except Exception:
        # The response already began with a 200, so main.py's AgentError handler
        # can no longer change the status: the same sentence goes out as an event.
        logger.exception("streamed turn failed game=%s turn=%s", state["game_id"], turn_number)
        # Guarded, so one submission still yields exactly one outcome: by this point
        # the turn may already have been counted as completed and committed, with
        # only best-effort work left to fail.
        if not sent_segment:
            TURN_OUTCOMES.labels("failed").inc()
            await queue.put(("error", {"status": 502, "detail": AGENT_ERROR_DETAIL}))
    finally:
        await queue.put((_FINISHED, None))


@router.post("/{game_id}/turn/stream")
async def stream_turn(
    game_id: UUID,
    payload: TurnSubmit,
    current_user: CurrentUser = Depends(get_current_user),
):
    """The same turn as above, reported while it happens.

    POST, not GET, and deliberately not an EventSource endpoint: with SameSite=Lax
    a cross-site link could trigger a cookie-authenticated GET, and that GET would
    spend money. The client reads this with fetch and parses the frames itself.
    """
    TURNS_SUBMITTED.inc()

    replay, state, turn_count = await _prepare_turn(game_id, payload, current_user)

    if replay is not None:
        # Already committed, so there is nothing to narrate: one segment, then done.
        async def replayed() -> AsyncGenerator[dict, None]:
            yield {"event": "segment", "data": json.dumps(replay)}
            yield {"event": "done", "data": "{}"}

        return EventSourceResponse(replayed(), headers=SSE_HEADERS)

    assert state is not None
    queue: asyncio.Queue[tuple[str, dict | None]] = asyncio.Queue()
    task = asyncio.create_task(
        _run_turn(state, _lock_key(game_id, payload.turn_number), payload.turn_number, queue)
    )
    _RUNNING_TURNS.add(task)
    task.add_done_callback(_RUNNING_TURNS.discard)

    # Wait for the task to say whether it got the lock. Doing this before any byte
    # of the response is written is what lets a duplicate submit get a real 409
    # status, identical to the JSON endpoint's, instead of a 200 carrying an error.
    first, _ = await queue.get()
    if first == _BUSY:
        logger.info("turn lock busy (duplicate in flight) game=%s turn=%s", game_id, payload.turn_number)
        raise _conflict(
            "This turn is already being generated. Retry in a moment.",
            turn_count, "lock_busy",
        )

    async def events() -> AsyncGenerator[dict, None]:
        while True:
            kind, data = await queue.get()
            if kind == _FINISHED:
                break
            yield {"event": kind, "data": json.dumps(data)}
        yield {"event": "done", "data": "{}"}

    return EventSourceResponse(events(), headers=SSE_HEADERS)
