import json
import math


def body_chars(payload: dict) -> int:
    """Characters of the whole request, so tools, schemas and images count too.

    ValueError when the body cannot be sent on as JSON: Python reads 1e999 as infinity and accepts
    half of a surrogate pair, but the HTTP client can write neither.
    """
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    text.encode()
    return len(text)


def chars_to_tokens(chars: int) -> int:
    return math.ceil(chars / 4)


def text_chars(value: object) -> int:
    if isinstance(value, str):
        return len(value)
    if isinstance(value, dict):
        return sum(text_chars(v) for v in value.values())
    if isinstance(value, list):
        return sum(text_chars(v) for v in value)
    return 0


def output_chars(payload: dict, part: str) -> int:
    """Characters a provider produced in an answer (part "message") or a stream chunk (part
    "delta"): content, reasoning and tool calls, so none of them is free when usage is missing."""
    choices = payload.get("choices")
    chars = 0
    for choice in choices if isinstance(choices, list) else []:
        piece = choice.get(part) if isinstance(choice, dict) else None
        if isinstance(piece, dict):
            chars += sum(
                text_chars(piece.get(name))
                for name in ("content", "reasoning_content", "tool_calls")
            )
    return chars


def completion_cap(max_tokens: int | None, max_completion_tokens: int | None, default: int) -> int:
    given = [v for v in (max_tokens, max_completion_tokens) if v is not None]
    return max(given) if given else default


def estimate_request(prompt_chars: int, cap: int, choices: int) -> int:
    return chars_to_tokens(prompt_chars) + cap * choices


def usage_numbers(usage: object) -> tuple[int, int] | None:
    if not isinstance(usage, dict):
        return None
    prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
    for value in (prompt, completion):
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return None
    return prompt, completion
