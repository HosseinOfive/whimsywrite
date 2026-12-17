"""One bracket around a graph node: time it, and announce it on the stream."""
from functools import wraps

from langgraph.config import get_stream_writer

from gateway.metrics import timed_node


def _announce(node: str):
    """Emit stage events through LangGraph's custom stream writer.

    Outside a streaming run -- which is every call from the JSON turn endpoint --
    get_stream_writer() returns a no-op, so this costs that path nothing and
    changes none of its behaviour.

    "start" fires always, "end" only on success: a node that raised has not ended,
    it failed, and the stream says so with an error event instead.
    """
    def decorator(fn):
        @wraps(fn)
        async def wrapper(*args, **kwargs):
            writer = get_stream_writer()
            writer({"node": node, "phase": "start"})
            result = await fn(*args, **kwargs)
            writer({"node": node, "phase": "end"})
            return result
        return wrapper
    return decorator


def instrumented_node(node: str):
    """Timing outside, announcement inside, so the recorded latency covers the
    node's real work and the name is written once rather than per decorator."""
    def decorator(fn):
        return timed_node(node)(_announce(node)(fn))
    return decorator
