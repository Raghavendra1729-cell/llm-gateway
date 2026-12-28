import asyncio
import time

import httpx
import pytest
from redis import asyncio as redis

from tests.conftest import (
    HTTP_TIMEOUT,
    TEST_REDIS_URL,
    auth,
    chat_body,
    create_key,
    post,
    usage_rows,
)

pytestmark = pytest.mark.integration


async def test_client_disconnect_mid_stream(mock, make_gateway):
    mock.set_behaviour(tokens_per_second=20)
    gw = make_gateway(mock.url)
    key = (await create_key(gw))["key"]
    async with (
        httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client,
        client.stream(
            "POST",
            f"{gw.url}/v1/chat/completions",
            json=chat_body(stream=True, max_tokens=60),
            headers=auth(key),
        ) as r,
    ):
        count = 0
        async for line in r.aiter_lines():
            if line.startswith("data:"):
                count += 1
            if count == 3:
                break
    for _ in range(100):
        if mock.stats()["cancelled"]:
            break
        await asyncio.sleep(0.05)
    stats = mock.stats()
    assert stats["cancelled"] == 1
    assert stats["active"] == 0
    row = (await usage_rows(1))[0]
    assert row["status"] == "client_cancelled"
    assert row["completion_tokens"] >= 1


async def test_client_disconnect_before_a_non_streaming_answer_cancels_the_upstream_call(
    mock, make_gateway
):
    mock.set_behaviour(latency_ms=3000)
    gw = make_gateway(mock.url)
    key = (await create_key(gw))["key"]
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        with pytest.raises(httpx.ReadTimeout):
            await client.post(
                f"{gw.url}/v1/chat/completions",
                json=chat_body(max_tokens=4),
                headers=auth(key),
                timeout=0.5,
            )
    rows = await usage_rows(1, timeout=10)
    assert [row["status"] for row in rows] == ["client_cancelled"]
    assert mock.stats()["cancelled"] == 1


async def budget_used(key_id: str, want: int, timeout: float = 10) -> int | None:
    budget = redis.Redis.from_url(TEST_REDIS_URL)
    deadline = time.monotonic() + timeout
    try:
        while True:
            names = [name async for name in budget.scan_iter(f"budget:{key_id}:*")]
            used = int(await budget.get(names[0])) if names else None
            if used == want or time.monotonic() > deadline:
                return used
            await asyncio.sleep(0.05)
    finally:
        await budget.aclose()


async def leave_early(gw, key: str, body: dict) -> None:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        with pytest.raises(httpx.ReadTimeout):
            await client.post(
                f"{gw.url}/v1/chat/completions", json=body, headers=auth(key), timeout=0.5
            )


async def test_leaving_after_the_provider_got_the_request_keeps_the_reservation(mock, make_gateway):
    mock.set_behaviour(latency_ms=3000)
    gw = make_gateway(mock.url)
    created = await create_key(gw, tpm_limit=300)
    body = chat_body(max_tokens=100)
    for count in (1, 2):
        await leave_early(gw, created["key"], body)
        rows = await usage_rows(count, timeout=10)
        assert [row["status"] for row in rows] == ["client_cancelled"] * count
    row = rows[0]
    reserved = row["prompt_tokens"] + row["completion_tokens"]
    assert row["tokens_estimated"] is True and row["completion_tokens"] == 100
    assert await budget_used(created["id"], 2 * reserved) == 2 * reserved
    mock.set_behaviour(latency_ms=0)
    r = await post(gw, created["key"], body)
    assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limit_exceeded"
