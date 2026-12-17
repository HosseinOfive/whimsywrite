"""Generic A2A client. Every agent call in the gateway goes through call_agent()."""
from uuid import uuid4

import httpx
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers import get_data_parts, get_message_text, new_data_part
from a2a.types import AgentCard, Message, Role, SendMessageRequest, TaskState

# Generous read timeout: the agent may be waiting on GPT-4o. Short connect timeout:
# if the agent isn't there at all, fail fast.
A2A_TIMEOUT = httpx.Timeout(60.0, connect=5.0)

# Agent cards rarely change; fetching one on every call would double the network hops.
_card_cache: dict[str, AgentCard] = {}


class AgentError(Exception):
    """An agent was reachable but did not complete its task."""


# What the player is told when an essential agent fails. Lives here, next to the
# error it describes, because two places report it: main.py's exception handler
# for ordinary requests, and the streaming turn, whose response has already begun
# with a 200 and so can only say it in an error event.
AGENT_ERROR_DETAIL = "The story engine is temporarily unavailable. Please try again."


async def _get_card(http: httpx.AsyncClient, base_url: str) -> AgentCard:
    card = _card_cache.get(base_url)
    if card is None:
        card = await A2ACardResolver(httpx_client=http, base_url=base_url).get_agent_card()
        _card_cache[base_url] = card  # cached only on success
    return card


async def _call_agent(base_url: str, payload: dict) -> dict:
    """Send one JSON payload to an A2A agent, return the JSON from its result artifact."""
    async with httpx.AsyncClient(timeout=A2A_TIMEOUT) as http:
        card = await _get_card(http, base_url)
        client = await create_client(
            agent=card, client_config=ClientConfig(streaming=False, httpx_client=http)
        )
        message = Message(
            message_id=str(uuid4()), role=Role.ROLE_USER, parts=[new_data_part(payload)]
        )
        task = None
        try:
            async for chunk in client.send_message(SendMessageRequest(message=message)):
                task = chunk.task
        finally:
            await client.close()

    if task is None:
        raise AgentError(f"{card.name}: no task returned")
    if task.status.state != TaskState.TASK_STATE_COMPLETED:
        reason = get_message_text(task.status.message) if task.status.message.parts else "no reason given"
        raise AgentError(f"{card.name} {TaskState.Name(task.status.state)}: {reason}")
    for artifact in task.artifacts:
        data = get_data_parts(artifact.parts)
        if data:
            return data[0]
    raise AgentError(f"{card.name}: completed with no data artifact")

async def call_agent(base_url: str, payload: dict) -> dict:
    """Send one JSON payload to an A2A agent. Every failure surfaces as AgentError."""
    try:
        return await _call_agent(base_url, payload)
    except AgentError:
        raise                                    # already in our vocabulary
    except Exception as e:
        # Unreachable, timed out, or a protocol error. Drop the cached card so the
        # next call rediscovers the agent instead of trusting a possibly stale entry.
        _card_cache.pop(base_url, None)
        raise AgentError(f"agent at {base_url} unreachable: {e!r}") from e