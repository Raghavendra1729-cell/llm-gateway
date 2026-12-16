import asyncio
import math
import statistics
import time
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx
from redis.asyncio import Redis

from app.errors import GatewayError

RUNS_PER_DAY = 30
REQUESTS_PER_RUN = 10
CONCURRENCY = 3
CALL_TIMEOUT_S = 20
ADDRESS_WAIT_S = 60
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


async def run(client: httpx.AsyncClient, base_url: str, key: str, model: str) -> dict:
    gate = asyncio.Semaphore(CONCURRENCY)

    async def one(i: int) -> tuple[str, int]:
        body = {
            "model": model,
            "messages": [{"role": "user", "content": PROMPTS[i % len(PROMPTS)]}],
            "max_tokens": 16,
            "stream": False,
            "user": "demo",
        }
        async with gate:
            started = time.monotonic()
            try:
                r = await client.post(
                    f"{base_url}/v1/chat/completions",
                    json=body,
                    headers={"Authorization": f"Bearer {key}"},
                    timeout=CALL_TIMEOUT_S,
                )
                code = str(r.status_code)
            except httpx.HTTPError:
                code = "error"
            return code, int((time.monotonic() - started) * 1000)

    results = await asyncio.gather(*(one(i) for i in range(REQUESTS_PER_RUN)))
    statuses = Counter(code for code, _ in results)
    good = [ms for code, ms in results if code == "200"]
    return {
        "sent": REQUESTS_PER_RUN,
        "ok": len(good),
        "failed": REQUESTS_PER_RUN - len(good),
        "statuses": dict(statuses),
        "p50_ms": int(statistics.median(good)) if good else None,
    }
