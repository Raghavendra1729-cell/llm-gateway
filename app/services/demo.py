import asyncio
import math
import random
import secrets
import statistics
import time
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx
from redis.asyncio import Redis

from app.errors import GatewayError

RUNS_PER_DAY = 50
REQUESTS_PER_RUN = 45
CONCURRENCY = 5
CALL_TIMEOUT_S = 20
ADDRESS_WAIT_S = 60
EXPIRES_IN_S = 1800
ALIASES = ["demo-fast", "demo-chat"]
VISITORS = ["ana", "ben", "chloe", "dev", "elif", "farid"]
PROMPTS = [
    "Say hello in five words.",
    "Name one prime number above 100.",
    "What colour is the sky at noon?",
    "Give me a one-word synonym for fast.",
    "Finish this: the quick brown fox",
    "What is 12 times 12?",
    "Name a planet with rings.",
]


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


async def run(client: httpx.AsyncClient, base_url: str, key: str, run_id: str) -> dict:
    gate = asyncio.Semaphore(CONCURRENCY)

    async def one(n: int) -> tuple[str, int]:
        body = {
            "model": random.choice(ALIASES),
            "messages": [{"role": "user", "content": random.choice(PROMPTS)}],
            "max_tokens": random.randint(16, 64),
            "stream": False,
            "user": random.choice(VISITORS),
        }
        async with gate:
            started = time.monotonic()
            try:
                r = await client.post(
                    f"{base_url}/v1/chat/completions",
                    json=body,
                    headers={
                        "Authorization": f"Bearer {key}",
                        "X-Request-Id": f"demo-{run_id}-{n}",
                    },
                    timeout=CALL_TIMEOUT_S,
                )
                code = str(r.status_code)
            except httpx.HTTPError:
                code = "error"
            return code, int((time.monotonic() - started) * 1000)

    results = await asyncio.gather(*(one(n) for n in range(REQUESTS_PER_RUN)))
    statuses = Counter(code for code, _ in results)
    good = [ms for code, ms in results if code == "200"]
    return {
        "run_id": run_id,
        "sent": REQUESTS_PER_RUN,
        "ok": len(good),
        "failed": REQUESTS_PER_RUN - len(good),
        "statuses": dict(statuses),
        "p50_ms": int(statistics.median(good)) if good else None,
        "expires_in_s": EXPIRES_IN_S,
    }
