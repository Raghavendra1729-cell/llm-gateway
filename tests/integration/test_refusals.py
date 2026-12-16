import asyncio
import time

import asyncpg
import httpx
import pytest

from tests.conftest import ADMIN_KEY, HTTP_TIMEOUT, TEST_DB_URL, chat_body, create_key, post

pytestmark = pytest.mark.integration

STATUSES = {
    "rate_limited",
    "user_rate_limited",
    "budget_exceeded",
    "limiter_unavailable",
    "usage_backlog_full",
}


async def admin_get(gw, path: str, **params) -> dict:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(f"{gw.url}{path}", params=params, headers={"X-Admin-Key": ADMIN_KEY})
    assert r.status_code == 200, r.text
    return r.json()


async def refused_summary(gw, status: str, count: int) -> dict:
    deadline = time.monotonic() + 5
    while True:
        summary = await admin_get(gw, "/admin/usage/summary")
        if summary["refused"][status] >= count or time.monotonic() > deadline:
            return summary
        await asyncio.sleep(0.1)


@pytest.fixture
def gw(make_gateway, mock):
    return make_gateway(mock.url, refusals_flush_s=0.2)


async def test_rate_limit_refusal_is_counted_per_minute_and_listed(gw):
    created = await create_key(gw, rpm_limit=1)
    assert (await post(gw, created["key"])).status_code == 200
    assert (await post(gw, created["key"])).status_code == 429
    summary = await refused_summary(gw, "rate_limited", 1)
    assert summary["refused"] == dict.fromkeys(STATUSES, 0) | {"rate_limited": 1}
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        text = (await client.get(f"{gw.url}/metrics")).text
    assert 'gateway_refused_total{reason="rate_limit_exceeded"} 1.0' in text
    (entry,) = summary["refused_per_minute"]
    assert (entry["status"], entry["count"]) == ("rate_limited", 1)
    listed = await admin_get(gw, "/admin/refusals", key_id=created["id"])
    (row,) = listed["data"]
    assert (row["key_id"], row["status"], row["count"]) == (created["id"], "rate_limited", 1)
    assert row["minute"] == entry["minute"]
    none = await admin_get(gw, "/admin/refusals", key_id=created["id"], status="budget_exceeded")
    assert none == {"data": []}


async def test_user_limit_refusal_is_counted_as_user_rate_limited(gw):
    key = (await create_key(gw, user_rpm_limit=1))["key"]
    assert (await post(gw, key, chat_body(user="a"))).status_code == 200
    assert (await post(gw, key, chat_body(user="a"))).status_code == 429
    summary = await refused_summary(gw, "user_rate_limited", 1)
    assert summary["refused"]["user_rate_limited"] == 1
    assert summary["refused"]["rate_limited"] == 0


async def test_budget_refusal_is_counted_as_budget_exceeded(gw):
    key = (await create_key(gw, daily_tokens=300))["key"]
    assert (await post(gw, key, chat_body(max_tokens=100))).status_code == 200
    assert (await post(gw, key, chat_body(max_tokens=250))).status_code == 429
    summary = await refused_summary(gw, "budget_exceeded", 1)
    assert summary["refused"]["budget_exceeded"] == 1


async def test_usage_backlog_full_is_counted(make_gateway, mock):
    gw = make_gateway(mock.url, usage_buffer_max=2, refusals_flush_s=0.2)
    key = (await create_key(gw))["key"]
    assert (await post(gw, key)).status_code == 200
    conn = await asyncpg.connect(TEST_DB_URL)
    tx = conn.transaction()
    await tx.start()
    try:
        await conn.execute("lock table usage_records in access exclusive mode")
        answers = [await post(gw, key) for _ in range(6)]
    finally:
        await tx.rollback()
        await conn.close()
    refused = sum(r.status_code == 503 for r in answers)
    assert refused > 0
    summary = await refused_summary(gw, "usage_backlog_full", refused)
    assert summary["refused"]["usage_backlog_full"] == refused


async def test_summary_always_lists_all_five_statuses(gw):
    summary = await admin_get(gw, "/admin/usage/summary")
    assert summary["refused"] == dict.fromkeys(STATUSES, 0)
    assert summary["refused_per_minute"] == []


async def test_refusals_limit_is_validated(gw):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(
            f"{gw.url}/admin/refusals", params={"limit": 0}, headers={"X-Admin-Key": ADMIN_KEY}
        )
    assert r.status_code == 400
