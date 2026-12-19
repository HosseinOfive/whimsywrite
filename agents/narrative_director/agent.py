import copy
import json
import logging
import os
from typing import Any, Literal

from mcp import Client
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

STORY_TOOLS_URL = os.getenv("STORY_TOOLS_URL", "http://127.0.0.1:9001/mcp")
KNOWLEDGE_TOOLS_URL = os.getenv("KNOWLEDGE_TOOLS_URL", "http://127.0.0.1:9002/mcp")

PLANNER_MODEL = "gpt-4o-mini"   # planning is a cheap judgment call; the writing stays on gpt-4o
MAX_ROUNDS = 3                  # hard cap: an LLM in a loop must not be able to loop forever
MODEL_TOP_K = 2                 # chunks per model-initiated search (code decides cost, not the model)

ALLOWED_TOOLS = {"search_lore"}                 # least privilege for the model: read-only, one tool
TRUSTED_PARAMS = {"user_tier", "genre", "game_id"}  # who/where: only code may set these
CODE_CONTROLLED = TRUSTED_PARAMS | {"top_k"}        # everything the model must not see or set

logger = logging.getLogger("narrative_director")

_openai_client: AsyncOpenAI | None = None


def planner_client() -> AsyncOpenAI:
    """The planner's OpenAI client, built once on first use.

    Lazy, not module-level, because AsyncOpenAI() RAISES OpenAIError at
    construction when OPENAI_API_KEY is missing or empty (openai 2.43: the empty
    string is treated exactly like absent, it does not defer to request time).
    At module scope that turns an absent credential into a boot failure for the
    whole agent -- which contradicts what run_narrative promises, that lore
    planning is best-effort and a failure still writes the scene. Built here, the
    same absence becomes one caught planning failure, as intended.

    That is also what lets the end-to-end stack blank the key: see
    docker-compose.e2e.yml.
    """
    global _openai_client
    if _openai_client is None:
        _openai_client = AsyncOpenAI()
    return _openai_client

Tier = Literal["free", "premium", "admin"]


class NarrativeInput(BaseModel):
    genre: str
    user_tier: Tier                             # trusted: from the JWT via the gateway
    user_choice: str = ""
    progress: int = Field(ge=0, le=100)
    world_facts: list[str] = []
    characters: list[dict[str, Any]] = []
    retrieved_lore: list[str] = []              # the World Builder's baseline lore


class NarrativeOutput(BaseModel):
    story_segment: str
    choices: list[str]
    progress_delta: int


# ---------- Tool exposure: discover via MCP, then trim what the model may control ----------

def to_openai_tool(tool) -> dict:
    """MCP tool -> OpenAI function schema, with trusted/code-controlled params REMOVED."""
    schema = copy.deepcopy(tool.input_schema)
    props = schema.get("properties", {})
    for p in CODE_CONTROLLED:
        props.pop(p, None)
    schema["required"] = [r for r in schema.get("required", []) if r not in CODE_CONTROLLED]
    return {
        "type": "function",
        "function": {"name": tool.name, "description": tool.description or "", "parameters": schema},
    }


async def run_tool_call(kc: Client, call, req: NarrativeInput, extra: list[str]) -> str:
    """Execute one model-requested call. Errors go BACK to the model as text so it can adjust."""
    name = call.function.name
    if name not in ALLOWED_TOOLS:
        return f"Error: tool '{name}' is not available."
    try:
        args = json.loads(call.function.arguments or "{}")
    except json.JSONDecodeError:
        return "Error: tool arguments were not valid JSON."

    # Defense in depth: the schema hid these, but a model can still TRY to send them.
    args = {k: v for k, v in args.items() if k not in CODE_CONTROLLED}
    args.update({"genre": req.genre, "user_tier": req.user_tier, "top_k": MODEL_TOP_K})
    logger.info("planner -> %s query=%r tier=%s", name, args.get("query"), args["user_tier"])

    result = await kc.call_tool(name, args)
    if result.is_error:
        return f"Error: {result.content}"
    chunks = result.structured_content["result"]
    for c in chunks:
        if c not in req.retrieved_lore and c not in extra:
            extra.append(c)
    return json.dumps(chunks) if chunks else "No lore found for that query."


PLANNER_PROMPT = """You are the narrative director of a {genre} interactive story.
The next scene is about to be written. Your only job now is to decide whether the writer
needs MORE lore than it already has.

If the player's choice involves specific places, factions, technology, creatures, or history
that the known lore doesn't cover, call search_lore with a short, specific query (one topic
per call). Make at most {max_rounds} searches. If the known lore is enough, call nothing and
reply with the single word DONE."""


async def gather_lore(req: NarrativeInput) -> list[str]:
    """The agentic part: the MODEL decides whether and what to search. Returns only NEW chunks."""
    extra: list[str] = []
    async with Client(KNOWLEDGE_TOOLS_URL) as kc:
        listed = await kc.list_tools()
        tools = [to_openai_tool(t) for t in listed.tools if t.name in ALLOWED_TOOLS]
        if not tools:
            return extra

        messages: list[dict] = [
            {"role": "system", "content": PLANNER_PROMPT.format(genre=req.genre, max_rounds=MAX_ROUNDS)},
            {"role": "user", "content": (
                f"Player's choice: {req.user_choice or '(opening scene)'}\n"
                f"Known lore: {json.dumps(req.retrieved_lore)}\n"
                f"Known facts: {json.dumps(req.world_facts)}\n"
                f"Characters: {json.dumps(req.characters)}"
            )},
        ]

        for _ in range(MAX_ROUNDS):
            resp = await planner_client().chat.completions.create(
                model=PLANNER_MODEL, messages=messages, tools=tools,
            )
            msg = resp.choices[0].message
            if not msg.tool_calls:
                break   # the model decided it has enough
            # The conversation must record the model's tool request before the tool results.
            messages.append({
                "role": "assistant",
                "content": msg.content,
                "tool_calls": [
                    {"id": c.id, "type": "function",
                     "function": {"name": c.function.name, "arguments": c.function.arguments}}
                    for c in msg.tool_calls
                ],
            })
            for call in msg.tool_calls:
                messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": await run_tool_call(kc, call, req, extra),
                })
    return extra


# ---------- The agent ----------

async def run_narrative(req: NarrativeInput) -> NarrativeOutput:
    lore = list(req.retrieved_lore)

    # The agentic step is best-effort INSIDE an essential agent: if planning fails,
    # write the scene exactly as before, with the baseline lore.
    try:
        extra = await gather_lore(req)
        lore += extra
        logger.info("planner added %d new lore chunk(s)", len(extra))
    except Exception:
        logger.exception("lore planning failed; continuing with baseline lore")

    async with Client(STORY_TOOLS_URL) as client:
        result = await client.call_tool("generate_story", {
            **req.model_dump(exclude={"user_tier", "retrieved_lore"}),
            "retrieved_lore": lore,
            # Re-added explicitly, AFTER the exclude, so it is visibly code-set:
            # the planner model never sees or supplies this.
            "user_tier": req.user_tier,
        })
    if result.is_error:
        raise RuntimeError(f"generate_story failed: {result.content}")
    return NarrativeOutput.model_validate(result.structured_content)