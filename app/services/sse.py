import json
from collections.abc import AsyncIterator

from app.services.tokens import usage_numbers


async def data_events(lines: AsyncIterator[str]) -> AsyncIterator[str]:
    parts: list[str] = []
    async for line in lines:
        if line == "":
            if parts:
                yield "\n".join(parts)
                parts = []
        elif line.startswith("data:"):
            parts.append(line[5:].removeprefix(" "))
    if parts:
        yield "\n".join(parts)


def event_bytes(data: str) -> bytes:
    lines = "".join(f"data: {line}\n" for line in data.split("\n"))
    return f"{lines}\n".encode()


def read_chunk(data: str) -> tuple[int, tuple[int, int] | None, bool]:
    """Content characters in a chunk, the (prompt, completion) usage if it carries one, and
    whether it carries any output (content, tool calls or reasoning)."""
    try:
        obj = json.loads(data)
    except ValueError:
        return 0, None, False
    if not isinstance(obj, dict):
        return 0, None, False
    chars = 0
    output = False
    for choice in obj.get("choices") or []:
        delta = choice.get("delta") or {}
        content = delta.get("content")
        if isinstance(content, str):
            chars += len(content)
        output = output or bool(
            content or delta.get("tool_calls") or delta.get("reasoning_content")
        )
    return chars, usage_numbers(obj.get("usage")), output
