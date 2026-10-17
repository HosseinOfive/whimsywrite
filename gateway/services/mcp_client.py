"""Shared helper for unwrapping MCP tool results in the gateway."""


def unwrap(result, tool: str):
    """Raise if the tool reported an error; otherwise return its structured output."""
    if result.is_error:
        raise RuntimeError(f"MCP tool {tool} failed: {result.content}")
    return result.structured_content