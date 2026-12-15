import json
from collections.abc import AsyncIterator

from app.services.tokens import output_chars, usage_numbers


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


def read_chunk(data: str) -> tuple[int, tuple[int, int] | None]:
    """Output characters in a chunk (content, reasoning and tool calls) and the
    (prompt, completion) usage if it carries one."""
    try:
        obj = json.loads(data)
    except ValueError:
        return 0, None
    if not isinstance(obj, dict):
        return 0, None
    return output_chars(obj, "delta"), usage_numbers(obj.get("usage"))
