import asyncio
import logging
import math
import random
import secrets
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

import httpx
from redis.asyncio import Redis

from app.errors import GatewayError
from app.services.ttl_cache import TTLCache

RUNS_PER_DAY = 50
REQUESTS_PER_RUN = 45
CONCURRENCY = 3
CALL_TIMEOUT_S = 20
ADDRESS_WAIT_S = 60
EXPIRES_IN_S = 1800
# A run is spread over about this long (a test can shorten it).
SPREAD_S = 25.0
# chat-app sends this many requests close together near the start, to trip a per-user limit.
BURST = 10
BURST_START, BURST_END = 0.04, 0.16  # as fractions of SPREAD_S
KEEP_FINISHED_S = 600
MAX_RUNS = 100
# While a run is going (and shortly after), the public numbers are cached for only this long.
LIVE_GRACE_S = 4

APPS = ["support-bot", "search", "summarizer", "chat-app"]
VISITOR = "visitor"
LABELS = [*APPS, VISITOR]
ALIAS_FOR = {
    "support-bot": "demo-chat",
    "chat-app": "demo-chat",
    "search": "demo-fast",
    "summarizer": "demo-long",
}
MAX_TOKENS = {
    "support-bot": (32, 96),
    "search": (16, 48),
    "summarizer": (96, 200),
    "chat-app": (24, 80),
}
PROMPTS = {
    "support-bot": [
        "My order has not arrived after five days. What should I do?",
        "How do I reset my password? I no longer have access to my old email address.",
        "Can I change the delivery address after I have paid? The order is not shipped yet.",
    ],
    "search": [
        "Name one prime number above 100.",
        "Capital of Australia?",
        "Who wrote Pride and Prejudice?",
        "What is 12 times 12?",
    ],
    "summarizer": [
        "Summarize in two sentences: A gateway sits between apps and AI providers. It checks API "
        "keys, applies rate limits, retries on another provider when one fails, and records how "
        "many tokens each call used. Teams use it so that each app does not have to rebuild the "
        "same plumbing, and so that one provider outage does not take every app down with it.",
        "Summarize in one sentence: The quarterly report shows traffic grew steadily, errors "
        "fell after the retry change shipped, and the slowest requests were all long prompts "
        "sent during the evening peak.",
    ],
    "chat-app": [
        "Say hello in five words.",
        "Tell me a fun fact about octopuses.",
        "Finish this: the quick brown fox",
        "Give me a one-word synonym for fast.",
    ],
}

log = logging.getLogger(__name__)

# The single requests a visitor can send, by the model each one asks for.
Case = Literal["answer", "failover", "unknown_model", "wrong_key"]
MODEL_FOR: dict[Case, str] = {
    "answer": "demo-fast",
    "failover": "demo-failover",
    "unknown_model": "gpt-4o",
    "wrong_key": "demo-fast",
}
WRONG_KEY = "gw_" + "x" * 32
SHOWN_HEADERS = ("x-gateway-", "x-ratelimit-", "x-request-id", "retry-after")


def seconds_until_midnight() -> int:
    now = datetime.now(UTC)
    tomorrow = datetime(now.year, now.month, now.day, tzinfo=UTC) + timedelta(days=1)
    return max(1, math.ceil((tomorrow - now).total_seconds()))


async def take_run(redis: Redis, address: str) -> None:
    """Allows one run: one per address per minute and RUNS_PER_DAY a day. Raises 429 or 503."""
    address_key = f"demo:ip:{address}"
    day_key = f"demo:day:{datetime.now(UTC):%Y%m%d}"
    try:
        if not await redis.set(address_key, 1, nx=True, ex=ADDRESS_WAIT_S):
            wait = max(1, await redis.ttl(address_key))
            raise GatewayError(
                429,
                "demo_limited",
                "one run per minute from your address, try again soon",
                {"Retry-After": str(wait)},
            )
        used = await redis.incr(day_key)
        if used == 1:
            await redis.expire(day_key, 86400)
        if used > RUNS_PER_DAY:
            await redis.delete(address_key)
            raise GatewayError(
                429,
                "demo_limited",
                "daily demo limit reached, try again tomorrow",
                {"Retry-After": str(seconds_until_midnight())},
            )
    except GatewayError:
        raise
    except Exception as exc:
        raise GatewayError(
            503, "demo_unavailable", "the demo cannot check its limits right now"
        ) from exc


def new_run_id() -> str:
    return secrets.token_hex(8)


def valid_run_id(value: str | None) -> bool:
    return value is not None and len(value) == 16 and all(c in "0123456789abcdef" for c in value)


@dataclass
class Progress:
    run_id: str
    total: int = REQUESTS_PER_RUN
    sent: int = 0
    ok: int = 0
    failed: int = 0
    refused: int = 0
    failovers: int = 0
    finished: bool = False
    finished_at: float | None = field(default=None, repr=False)

    def public(self) -> dict:
        return {k: v for k, v in asdict(self).items() if k != "finished_at"}


# In this process only, newest last. Nothing here is stored in a database.
RUNS: dict[str, Progress] = {}


def prune(now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    for run_id, progress in list(RUNS.items()):
        if progress.finished_at is not None and now - progress.finished_at > KEEP_FINISHED_S:
            del RUNS[run_id]
    while len(RUNS) > MAX_RUNS:
        del RUNS[next(iter(RUNS))]


def progress_of(run_id: str) -> dict | None:
    prune()
    progress = RUNS.get(run_id) if valid_run_id(run_id) else None
    return progress.public() if progress else None


def live() -> bool:
    """True while a run is going or ended a moment ago, so the numbers are cached briefly."""
    now = time.monotonic()
    return any(p.finished_at is None or now - p.finished_at < LIVE_GRACE_S for p in RUNS.values())


def plan() -> list[tuple[float, str, str]]:
    """(start offset in seconds, app, user) for each request, in the order they start."""
    items: list[tuple[float, str, str]] = []
    for _ in range(BURST):
        offset = random.uniform(BURST_START, BURST_END) * SPREAD_S
        items.append((offset, "chat-app", "chat-app"))
    for _ in range(REQUESTS_PER_RUN - BURST):
        app = random.choice(APPS)
        items.append((random.uniform(0, SPREAD_S), app, f"{app}-{random.randint(1, 3)}"))
    return sorted(items)


def request_body(app: str, user: str) -> dict:
    low, high = MAX_TOKENS[app]
    return {
        "model": ALIAS_FOR[app],
        "messages": [{"role": "user", "content": random.choice(PROMPTS[app])}],
        "max_tokens": random.randint(low, high),
        "stream": False,
        "user": user,
    }


def forget_numbers(cache: TTLCache) -> None:
    """Cached numbers would hide the rows that are about to arrive."""
    for name in [k for k in cache.entries if not k.startswith("demo_")]:
        del cache.entries[name]


def start(state, base_url: str, key: str, run_id: str, background: set[asyncio.Task]) -> dict:
    """Starts a run as a background task and returns at once."""
    prune()
    progress = RUNS[run_id] = Progress(run_id)
    forget_numbers(state.public_cache)
    task = asyncio.create_task(run(state.http, base_url, key, progress))
    background.add(task)
    task.add_done_callback(background.discard)
    return {"run_id": run_id, "total": progress.total, "expires_in_s": EXPIRES_IN_S}


async def send(
    client: httpx.AsyncClient, base_url: str, key: str, body: dict, request_id: str
) -> httpx.Response:
    return await client.post(
        f"{base_url}/v1/chat/completions",
        json=body,
        headers={"Authorization": f"Bearer {key}", "X-Request-Id": request_id},
        timeout=CALL_TIMEOUT_S,
    )


async def try_case(client: httpx.AsyncClient, base_url: str, key: str, case: Case) -> dict:
    body = {
        "model": MODEL_FOR[case],
        "messages": [{"role": "user", "content": "Say hello."}],
        "max_tokens": 11,
    }
    sent_key = WRONG_KEY if case == "wrong_key" else key
    began = time.monotonic()
    try:
        r = await send(client, base_url, sent_key, body, f"demo-{new_run_id()}-0-{VISITOR}")
        answer = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise GatewayError(502, "demo_unavailable", "the request got no answer") from exc
    shown = {k: v for k, v in r.headers.items() if k.startswith(SHOWN_HEADERS)}
    return {
        "request": body,
        "status": r.status_code,
        "took_ms": int((time.monotonic() - began) * 1000),
        "headers": shown,
        "body": answer,
    }


async def run(client: httpx.AsyncClient, base_url: str, key: str, progress: Progress) -> None:
    gate = asyncio.Semaphore(CONCURRENCY)
    started_at = time.monotonic()

    async def one(n: int, offset: float, app: str, user: str) -> None:
        await asyncio.sleep(max(0.0, offset - (time.monotonic() - started_at)))
        async with gate:
            try:
                request_id = f"demo-{progress.run_id}-{n}-{app}"
                r = await send(client, base_url, key, request_body(app, user), request_id)
                code = r.status_code
                failovers = int(r.headers.get("x-gateway-failovers", "0") or 0)
            except (httpx.HTTPError, ValueError):
                code, failovers = 0, 0
        progress.sent += 1
        progress.failovers += failovers
        if code == 200:
            progress.ok += 1
        elif code == 429:
            progress.refused += 1
        else:
            progress.failed += 1

    try:
        await asyncio.gather(
            *(one(n, *item) for n, item in enumerate(plan())), return_exceptions=True
        )
    finally:
        progress.finished = True
        progress.finished_at = time.monotonic()
