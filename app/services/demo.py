import asyncio
import logging
import math
import random
import secrets
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Literal

import httpx
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.clients.db import DB_ERRORS
from app.errors import GatewayError
from app.repositories import demo_runs
from app.repositories.demo_runs import DemoRun, request_ids
from app.services.router import alias_list

RUNS_PER_DAY = 50
REQUESTS_PER_RUN = 45
CONCURRENCY = 3
CALL_TIMEOUT_S = 20
ADDRESS_WAIT_S = 60
# Single requests per minute, from all visitors together.
TRIES_PER_MINUTE = 60
# A run is spread over about this long (a test can shorten it).
SPREAD_S = 25.0
# The last usage rows are written just after the last answers.
SETTLE_S = 1.0
# chat-app sends this many requests close together near the start, to trip a per-user limit.
BURST = 10
BURST_START, BURST_END = 0.04, 0.16  # as fractions of SPREAD_S

APPS = ["support-bot", "search", "summarizer", "chat-app"]
VISITOR = "visitor"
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
# The other cases are refused before a provider is chosen, so they leave no usage row.
CASES_WITH_A_ROW = {"answer", "failover"}
WRONG_KEY = "gw_" + "x" * 32
SHOWN_HEADERS = ("x-gateway-", "x-ratelimit-", "x-request-id", "retry-after")


def seconds_until_midnight() -> int:
    now = datetime.now(UTC)
    tomorrow = datetime(now.year, now.month, now.day, tzinfo=UTC) + timedelta(days=1)
    return max(1, math.ceil((tomorrow - now).total_seconds()))


def limited(message: str, wait_s: int) -> GatewayError:
    return GatewayError(429, "demo_limited", message, {"Retry-After": str(wait_s)})


@contextmanager
def limits_required() -> Iterator[None]:
    """Without Redis the shared limits cannot be checked, so the demo refuses."""
    try:
        yield
    except (RedisError, OSError) as exc:
        raise GatewayError(
            503, "demo_unavailable", "the demo cannot check its limits right now"
        ) from exc


async def count_use(redis: Redis, name: str, expires_s: int) -> int:
    """How often `name` was used, this time included."""
    used = await redis.incr(name)
    if used == 1:
        await redis.expire(name, expires_s)
    return used


async def take_run(redis: Redis, address: str) -> None:
    """Allows one run: one per address per minute and RUNS_PER_DAY a day. Raises 429 or 503."""
    address_key = f"demo:ip:{address}"
    with limits_required():
        if not await redis.set(address_key, 1, nx=True, ex=ADDRESS_WAIT_S):
            wait = max(1, await redis.ttl(address_key))
            raise limited("one run per minute from your address, try again soon", wait)
        if await count_use(redis, f"demo:day:{datetime.now(UTC):%Y%m%d}", 86400) > RUNS_PER_DAY:
            await redis.delete(address_key)
            raise limited("daily demo limit reached, try again tomorrow", seconds_until_midnight())


async def take_try(redis: Redis) -> None:
    """Allows TRIES_PER_MINUTE single requests from all visitors together. Raises 429 or 503."""
    now = int(time.time())
    with limits_required():
        if await count_use(redis, f"demo:tries:{now // 60}", 60) > TRIES_PER_MINUTE:
            raise limited("too many visitors are trying this, try again soon", 60 - now % 60)


def new_run_id() -> str:
    return secrets.token_hex(8)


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


def start(state, key_id: str) -> DemoRun:
    """Starts a run in the background and returns at once. state.demo_run is the run that is going:
    one at a time, in this process only, so a restart in the middle just ends it."""
    run = state.demo_run = DemoRun(new_run_id(), started_at=datetime.now(UTC))
    task = asyncio.create_task(play(state, key_id, run))
    state.background.add(task)
    task.add_done_callback(state.background.discard)
    return run


async def play(state, key_id: str, run: DemoRun) -> None:
    base_url = state.settings.demo_base_url.rstrip("/")
    try:
        # A run without one answer (the key's daily budget is used up) must not replace a good one.
        if await send_all(state.http, base_url, state.settings.demo_key, run):
            finished_at = datetime.now(UTC)
            await asyncio.sleep(SETTLE_S)
            await demo_runs.save(state.db, key_id, replace(run, finished_at=finished_at))
    except DB_ERRORS as exc:
        log.warning("could not save the example run", extra={"reason": type(exc).__name__})
    finally:
        state.demo_run = None
        # What was read during the run may miss its last rows.
        state.public_cache.clear()


async def send(
    client: httpx.AsyncClient, base_url: str, key: str, body: dict, request_id: str
) -> httpx.Response:
    return await client.post(
        f"{base_url}/v1/chat/completions",
        json=body,
        headers={"Authorization": f"Bearer {key}", "X-Request-Id": request_id},
        timeout=CALL_TIMEOUT_S,
    )


async def try_case(
    client: httpx.AsyncClient, base_url: str, key: str, case: Case, aliases: Iterable[str]
) -> dict:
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
    error = answer.get("error")
    if error:
        # The public page names only the example models.
        examples = alias_list(a for a in aliases if a.startswith("demo-"))
        error["message"] = error["message"].replace(alias_list(aliases), examples)
    shown = {k: v for k, v in r.headers.items() if k.startswith(SHOWN_HEADERS)}
    return {
        "request": body,
        "status": r.status_code,
        "took_ms": int((time.monotonic() - began) * 1000),
        "headers": shown,
        "body": answer,
    }


async def send_all(client: httpx.AsyncClient, base_url: str, key: str, run: DemoRun) -> bool:
    """Sends the requests of a run and says whether at least one was answered."""
    gate = asyncio.Semaphore(CONCURRENCY)
    began = time.monotonic()

    async def one(n: int, offset: float, app: str, user: str) -> bool:
        await asyncio.sleep(max(0.0, offset - (time.monotonic() - began)))
        request_id = f"{request_ids(run.run_id)}{n}-{app}"
        async with gate:
            try:
                r = await send(client, base_url, key, request_body(app, user), request_id)
            except httpx.HTTPError as exc:
                log.warning("an example request got no answer", extra={"reason": repr(exc)})
                return False
            if r.status_code == 429:
                run.refused_at.append(round(time.monotonic() - began, 1))
            return r.status_code == 200

    return any(await asyncio.gather(*(one(n, *item) for n, item in enumerate(plan()))))
