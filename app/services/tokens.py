import json
import math


def body_chars(payload: dict) -> int:
    """Characters of the whole request, so tools, schemas and images count too."""
    return len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))


def chars_to_tokens(chars: int) -> int:
    return math.ceil(chars / 4)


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
