"""Shared helper for unwrapping MCP tool results in the gateway."""


def error_text(result) -> str:
    """The human-readable message an errored tool result carries.

    `result.content` is a LIST of content parts (TextContent, ImageContent,
    ResourceLink, ...), and interpolating it into a string gives you pydantic's
    repr of that list:

        [TextContent(type='text', text='<the actual message>',
                     annotations=None, meta=None)]

    which is what every MCP tool error the gateway logged or returned used to
    look like. That is noise in a log, and it is worse than noise in anything
    that reads the message: parse_cap_error matched the cap's reset timestamp
    with \\S+ and captured the closing quote and comma out of this repr, so a
    narration cap refusal surfaced as a 500. Caps are simply where it broke
    something first.

    Non-text parts are described rather than dropped, so a tool that returned an
    image with no text does not produce an empty error. Falls back to the repr
    only when there is nothing else to say, because an ugly message beats a
    silent one.
    """
    parts = []
    for part in result.content or []:
        text = getattr(part, "text", None)
        parts.append(text if text is not None else f"<{getattr(part, 'type', 'unknown')} content>")
    return "; ".join(p for p in parts if p) or repr(result.content)


def unwrap(result, tool: str):
    """Raise if the tool reported an error; otherwise return its structured output."""
    if result.is_error:
        raise RuntimeError(f"MCP tool {tool} failed: {error_text(result)}")
    return result.structured_content
