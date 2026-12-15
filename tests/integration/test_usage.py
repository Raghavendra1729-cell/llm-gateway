import asyncio
import json
import math

import asyncpg
import httpx
import pytest

from app.repositories import usage as usage_repo
from app.repositories.usage import UsageRow
from tests.conftest import HTTP_TIMEOUT, TEST_DB_URL, auth, chat_body, create_key, post, usage_rows

pytestmark = pytest.mark.integration


def row_for(key_id: str, request_id: str) -> UsageRow:
    return UsageRow(
        request_id=request_id,
        client_request_id="client",
        key_id=key_id,
        alias="mock",
        provider="mock",
        model="mock-1",
        prompt_tokens=1,
        completion_tokens=1,
        tokens_estimated=False,
        status="ok",
        failovers=0,
        ttft_ms=1,
        total_ms=2,
        gateway_ms=1,
    )


async def test_same_gateway_request_id_inserted_twice_gives_one_row(gateway):
    created = await create_key(gateway)
    pool = await asyncpg.create_pool(TEST_DB_URL, min_size=1, max_size=2)
    try:
        row = row_for(created["id"], "gw_fixed")
        await usage_repo.insert_rows(pool, [row])
        await usage_repo.insert_rows(pool, [row, row_for(created["id"], "gw_other")])
    finally:
        await pool.close()
    rows = await usage_rows(2)
    assert sorted(r["request_id"] for r in rows) == ["gw_fixed", "gw_other"]


async def test_two_requests_with_same_client_id_give_two_rows(gateway):
    key = (await create_key(gateway))["key"]
    for _ in range(2):
        await post(gateway, key, headers={"X-Request-Id": "same-id"})
    rows = await usage_rows(2, client_request_id="same-id")
    assert len(rows) == 2
    assert rows[0]["request_id"] != rows[1]["request_id"]


async def test_usage_estimated_when_provider_sends_no_usage(gateway, mock):
    mock.set_behaviour(include_usage=False)
    key = (await create_key(gateway))["key"]
    body = chat_body(max_tokens=8)
    r = await post(gateway, key, body)
    row = (await usage_rows(1))[0]
    content = r.json()["choices"][0]["message"]["content"]
    assert row["tokens_estimated"] is True
    assert row["completion_tokens"] == math.ceil(len(content) / 4)
    assert row["prompt_tokens"] == math.ceil(len(json.dumps(body, separators=(",", ":"))) / 4)


async def stream_chars(gw, key, **fields) -> int:
    chars = 0
    async with (
        httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client,
        client.stream(
            "POST",
            f"{gw.url}/v1/chat/completions",
            json=chat_body(stream=True, **fields),
            headers=auth(key),
        ) as r,
    ):
        async for line in r.aiter_lines():
            if line.startswith("data: {") and "choices" in line:
                for choice in json.loads(line[6:])["choices"]:
                    chars += len(choice["delta"].get("content") or "")
    return chars


async def test_accounting_matches_provider_exactly_for_completed_requests(gateway, mock):
    key = (await create_key(gateway))["key"]
    for i in range(4):
        await post(gateway, key, chat_body(max_tokens=3 + i))
        await stream_chars(gateway, key, max_tokens=5 + i)
    rows = await usage_rows(8)
    stats = mock.stats()
    assert all(r["status"] == "ok" and not r["tokens_estimated"] for r in rows)
    assert sum(r["prompt_tokens"] for r in rows) == stats["prompt_tokens_sent"]
    assert sum(r["completion_tokens"] for r in rows) == stats["completion_tokens_sent"]


async def test_accounting_for_interrupted_streams_counts_what_was_relayed(make_gateway, mock):
    """A stream cut short has no provider usage, so tokens are estimated from the text relayed.

    The provider counts words, the gateway counts characters / 4, so these rows cannot equal the
    provider's numbers. What is guaranteed: the row is flagged as estimated and equals
    ceil(chars relayed / 4). For a dropped stream the client sees everything the gateway relayed.
    """
    gw = make_gateway(mock.url)
    key = (await create_key(gw))["key"]
    mock.set_behaviour(fail_after_tokens=6)
    seen = await stream_chars(gw, key, max_tokens=20)
    row = (await usage_rows(1))[0]
    assert row["status"] == "stream_error" and row["tokens_estimated"] is True
    assert row["completion_tokens"] == math.ceil(seen / 4)

    mock.set_behaviour(fail_after_tokens=None, tokens_per_second=30)
    async with (
        httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client,
        client.stream(
            "POST",
            f"{gw.url}/v1/chat/completions",
            json=chat_body(stream=True, max_tokens=60),
            headers=auth(key),
        ) as r,
    ):
        async for line in r.aiter_lines():
            if '"content"' in line:
                break
    for _ in range(100):
        if mock.stats()["cancelled"]:
            break
        await asyncio.sleep(0.05)
    cancelled = (await usage_rows(2))[1]
    assert cancelled["status"] == "client_cancelled" and cancelled["tokens_estimated"] is True
    assert cancelled["completion_tokens"] >= 1
    assert cancelled["completion_tokens"] <= math.ceil(
        len(" ".join(f"tok{i}" for i in range(60))) / 4
    )
