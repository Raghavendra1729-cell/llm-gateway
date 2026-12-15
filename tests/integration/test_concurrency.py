import asyncio
import os
import time
from collections import Counter

import httpx
import pytest

from tests.conftest import auth, chat_body, create_key

RUNS = int(os.environ.get("LIMIT_TEST_RUNS", "1"))


async def burst(gw, key: str, users: list[str | None], total: int) -> tuple[list, float]:
    # macOS keeps at most 128 connections waiting to be accepted, and the gateway runs in this
    # same process. So: at most 100 connections, and retry a connect that still fails (a retried
    # connect has sent nothing, so no request is ever sent twice).
    limits = httpx.Limits(max_connections=100, max_keepalive_connections=100)
    transport = httpx.AsyncHTTPTransport(retries=3, limits=limits)
    async with httpx.AsyncClient(transport=transport, timeout=30) as client:

        def send(i: int):
            body = chat_body(max_tokens=4, user=users[i % len(users)])
            return client.post(f"{gw.url}/v1/chat/completions", json=body, headers=auth(key))

        began = time.monotonic()
        responses = await asyncio.gather(*(send(i) for i in range(total)))
        return responses, time.monotonic() - began


def check_counts(result: tuple[list, float], limit_per_minute: int, total: int) -> None:
    """Exactly `limit` pass, plus at most the tokens that legitimately refilled while it ran."""
    responses, elapsed = result
    passed = sum(r.status_code == 200 for r in responses)
    limited = sum(r.status_code == 429 for r in responses)
    codes = Counter(r.status_code for r in responses)
    assert passed + limited == total, f"status codes: {dict(codes)}"
    refill = int(elapsed * limit_per_minute / 60)
    assert limit_per_minute <= passed <= limit_per_minute + refill, f"status codes: {dict(codes)}"


async def check_key_rpm(gw) -> None:
    key = (await create_key(gw, rpm_limit=20))["key"]
    check_counts(await burst(gw, key, [None], 200), 20, 200)


async def check_user_rpm(gw) -> None:
    key = (await create_key(gw, rpm_limit=1000, user_rpm_limit=5))["key"]
    check_counts(await burst(gw, key, ["u1"], 200), 5, 200)
    other, _ = await burst(gw, key, ["u2"], 1)
    assert other[0].status_code == 200


@pytest.mark.integration
async def test_key_rpm_exactly_20_of_200(gateway):
    await check_key_rpm(gateway)


@pytest.mark.integration
async def test_user_rpm_exactly_5_of_200_and_other_user_unaffected(gateway):
    await check_user_rpm(gateway)


@pytest.mark.integration
@pytest.mark.concurrency
@pytest.mark.parametrize("run", range(RUNS))
async def test_key_rpm_repeated(gateway, run):
    await check_key_rpm(gateway)


@pytest.mark.integration
@pytest.mark.concurrency
@pytest.mark.parametrize("run", range(RUNS))
async def test_user_rpm_repeated(gateway, run):
    await check_user_rpm(gateway)
