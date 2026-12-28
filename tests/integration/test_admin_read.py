import httpx
import pytest
import redis

from tests.conftest import (
    ADMIN_KEY,
    HTTP_TIMEOUT,
    TEST_REDIS_URL,
    chat_body,
    create_key,
    post,
    usage_rows,
)

pytestmark = pytest.mark.integration
ADMIN = {"X-Admin-Key": ADMIN_KEY}


async def admin_get(gw, path: str, **params) -> httpx.Response:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        return await client.get(f"{gw.url}{path}", params=params, headers=ADMIN)


async def send(gw, key: str, count: int, **kwargs) -> list[httpx.Response]:
    return [await post(gw, key, **kwargs) for _ in range(count)]


async def test_read_routes_need_the_admin_key(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for path in ("/admin/usage/summary", "/admin/requests", "/admin/providers"):
            assert (await client.get(f"{gateway.url}{path}")).status_code == 401


async def test_paging_returns_every_row_exactly_once_newest_first(mock, gateway):
    key = (await create_key(gateway))["key"]
    await send(gateway, key, 7)
    rows = await usage_rows(7)
    seen, cursor, pages = [], None, 0
    while True:
        params = {"limit": 3} | ({"cursor": cursor} if cursor else {})
        page = (await admin_get(gateway, "/admin/requests", **params)).json()
        seen += [r["id"] for r in page["data"]]
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert pages == 3
    assert seen == sorted((r["id"] for r in rows), reverse=True)
    assert len(set(seen)) == 7


async def test_limit_is_checked(gateway):
    assert (await admin_get(gateway, "/admin/requests", limit=0)).status_code == 400
    assert (await admin_get(gateway, "/admin/requests", limit=201)).status_code == 400


async def test_cursor_past_bigint_is_rejected(gateway):
    assert (await admin_get(gateway, "/admin/requests", cursor=2**63)).status_code == 400
    assert (await admin_get(gateway, "/admin/requests", cursor=-1)).status_code == 400


async def test_filters(start_mocks, make_gateway):
    first, second = start_mocks(2)
    gw = make_gateway([first.url, second.url])
    key_a = await create_key(gw)
    key_b = await create_key(gw)
    await post(gw, key_a["key"], headers={"X-Request-Id": "trace-1"})
    first.set_behaviour(error_rate=1)
    await post(gw, key_b["key"], headers={"X-Request-Id": "trace-2"})
    second.set_behaviour(error_rate=1)
    failed = await post(gw, key_b["key"], headers={"X-Request-Id": "trace-3"})
    assert failed.status_code == 502
    await usage_rows(3)

    def ids(body: dict) -> list[str]:
        return sorted(r["client_request_id"] for r in body["data"])

    async def query(**params) -> list[str]:
        return ids((await admin_get(gw, "/admin/requests", **params)).json())

    assert await query(client_request_id="trace-2") == ["trace-2"]
    assert await query(key_id=key_a["id"]) == ["trace-1"]
    assert await query(key_id=key_b["id"]) == ["trace-2", "trace-3"]
    assert await query(provider="mock1") == ["trace-2", "trace-3"]
    assert await query(status="upstream_error") == ["trace-3"]
    assert await query(failovers_gt0="true") == ["trace-2", "trace-3"]
    assert await query(key_id=key_b["id"], status="ok") == ["trace-2"]


async def test_request_detail_by_gateway_id(mock, gateway):
    key = (await create_key(gateway))["key"]
    r = await post(gateway, key)
    gateway_id = r.headers["x-gateway-request-id"]
    await usage_rows(1)
    found = await admin_get(gateway, f"/admin/requests/{gateway_id}")
    assert found.status_code == 200
    assert found.json()["request_id"] == gateway_id
    assert found.json()["provider"] == "mock"
    missing = await admin_get(gateway, "/admin/requests/gw_missing")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


async def test_summary_matches_the_rows(mock, gateway):
    key = (await create_key(gateway))["key"]
    await send(gateway, key, 2, body=chat_body(max_tokens=4))
    await send(gateway, key, 2, body=chat_body(max_tokens=3))
    rows = await usage_rows(4)
    summary = (await admin_get(gateway, "/admin/usage/summary")).json()
    assert summary["requests"] == 4
    assert summary["prompt_tokens"] == sum(r["prompt_tokens"] for r in rows)
    assert summary["completion_tokens"] == sum(r["completion_tokens"] for r in rows) == 14
    assert summary["failovers"] == 0
    per_minute = summary["per_minute"]
    assert sum(m["requests"] for m in per_minute) == 4
    assert {m["provider"] for m in per_minute} == {"mock"}


async def test_summary_counts_failovers_and_filters_by_day(start_mocks, make_gateway):
    first, second = start_mocks(2)
    first.set_behaviour(error_rate=1)
    gw = make_gateway([first.url, second.url])
    key = (await create_key(gw))["key"]
    await send(gw, key, 2)
    await usage_rows(2)
    summary = (await admin_get(gw, "/admin/usage/summary")).json()
    assert summary["failovers"] == 2
    assert [m["provider"] for m in summary["per_minute"]] == ["mock1"]
    old = (await admin_get(gw, "/admin/usage/summary", day="2020-01-01")).json()
    assert old["requests"] == 0


async def test_metrics_show_requests_failovers_and_limits(start_mocks, make_gateway):
    first, second = start_mocks(2)
    first.set_behaviour(error_rate=1)
    gw = make_gateway([first.url, second.url])
    key = (await create_key(gw, rpm_limit=3))["key"]
    await send(gw, key, 3)
    assert (await post(gw, key)).status_code == 429
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        text = (await client.get(f"{gw.url}/metrics")).text
    assert 'gateway_requests_total{alias="mock",provider="mock1",status="ok"} 3.0' in text
    assert 'gateway_failovers_total{from_provider="mock",to_provider="mock1"} 3.0' in text
    assert 'gateway_rate_limited_total{kind="rate_limit_exceeded"} 1.0' in text
    assert 'gateway_tokens_total{direction="completion"}' in text
    assert 'gateway_provider_up{provider="mock"} 1.0' in text
    assert "gateway_added_latency_seconds_bucket" in text
    assert "gateway_ttft_seconds_count" in text


def budget_keys() -> list[bytes]:
    client = redis.Redis.from_url(TEST_REDIS_URL)
    try:
        return client.keys("budget:*")
    finally:
        client.close()


async def used_by_key(gw) -> dict[str, int]:
    rows = (await admin_get(gw, "/admin/keys")).json()
    return {row["id"]: row["tokens_used_today"] for row in rows}


async def test_tokens_used_today_comes_from_postgres_when_redis_lost_the_counter(gateway):
    created = await create_key(gateway)
    await send(gateway, created["key"], 2)
    rows = await usage_rows(2)
    total = sum(r["prompt_tokens"] + r["completion_tokens"] for r in rows)
    assert total > 0
    client = redis.Redis.from_url(TEST_REDIS_URL)
    client.delete(*budget_keys())
    client.close()
    assert (await used_by_key(gateway))[created["id"]] == total


async def test_tokens_used_today_keeps_the_redis_value_when_the_counter_exists(gateway):
    created = await create_key(gateway)
    await send(gateway, created["key"], 1)
    await usage_rows(1)
    client = redis.Redis.from_url(TEST_REDIS_URL)
    (counter,) = budget_keys()
    client.set(counter, 12345)
    client.close()
    assert (await used_by_key(gateway))[created["id"]] == 12345
