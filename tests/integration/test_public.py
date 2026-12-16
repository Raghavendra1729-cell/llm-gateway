import asyncpg
import httpx
import pytest

from tests.conftest import HTTP_TIMEOUT, TEST_DB_URL, create_key

pytestmark = pytest.mark.integration
OWNER_NAME = "secret-owner-name"
EVENT_DETAIL = "upstream said: secret-event-detail"
ROW_IDS = [("gw_secret_one", "client-secret-one"), ("gw_secret_two", "client-secret-two")]
INSERT_ROW = (
    "insert into usage_records (request_id, client_request_id, key_id, alias, provider, model,"
    " prompt_tokens, completion_tokens, status, failovers, ttft_ms, total_ms, gateway_ms)"
    " values ($1, $2, $3::uuid, 'mock', $4, 'mock-1', $5, $6, $7, $8, $9, $10, 5)"
)


async def sql(query: str, *args):
    conn = await asyncpg.connect(TEST_DB_URL)
    try:
        return await conn.fetch(query, *args)
    finally:
        await conn.close()


async def seed(key_id: str) -> None:
    (one, client_one), (two, client_two) = ROW_IDS
    await sql(INSERT_ROW, one, client_one, key_id, "mock", 10, 20, "ok", 1, 40, 100)
    await sql(INSERT_ROW, two, client_two, key_id, "mock1", 5, 0, "upstream_error", 0, None, 300)
    await sql(
        "insert into refused_requests (minute, key_id, status, count)"
        " values (date_trunc('minute', now()), $1::uuid, 'rate_limited', 3)",
        key_id,
    )
    await sql(
        "insert into provider_events (provider, event, detail) values ('mock', 'down', $1)",
        EVENT_DETAIL,
    )


@pytest.fixture
async def seeded(gateway):
    created = await create_key(gateway, name=OWNER_NAME)
    key_hash = (await sql("select key_hash from api_keys"))[0]["key_hash"]
    await seed(created["id"])
    return gateway, created, key_hash


async def get(gw, path: str, **params) -> httpx.Response:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=False) as client:
        return await client.get(f"{gw.url}{path}", params=params)


async def test_summary_needs_no_auth_and_adds_up(seeded):
    gw, _, _ = seeded
    r = await get(gw, "/public/summary")
    assert r.status_code == 200
    body = r.json()
    assert body["window_hours"] == 24
    assert body["all_time"]["requests"] == 2
    assert body["all_time"]["tokens"] == 35
    assert body["all_time"]["first_request_at"]
    window = body["window"]
    assert (window["requests"], window["ok"], window["errors"]) == (2, 1, 1)
    assert window["success_rate"] == 0.5
    assert (window["prompt_tokens"], window["completion_tokens"]) == (15, 20)
    assert (window["failovers"], window["requests_with_failover"]) == (1, 1)
    assert window["p50_ms"] == 100
    assert window["p95_ms"] == 300
    assert window["ttft_p50_ms"] == 40
    assert window["by_status"] == {"ok": 1, "upstream_error": 1}
    assert window["by_provider"] == {"mock": 1, "mock1": 1}
    assert body["refused"]["rate_limited"] == 3
    assert body["refused"]["budget_exceeded"] == 0
    assert body["refused_total"] == 3


async def test_empty_summary_has_nulls_not_errors(gateway):
    body = (await get(gateway, "/public/summary")).json()
    assert body["window"]["requests"] == 0
    assert body["window"]["success_rate"] is None
    assert body["window"]["p50_ms"] is None
    assert body["all_time"]["first_request_at"] is None


async def test_timeseries_has_every_bucket(seeded):
    gw, _, _ = seeded
    day = (await get(gw, "/public/timeseries")).json()
    assert (day["range"], day["bucket"], len(day["points"])) == ("24h", "hour", 24)
    last = day["points"][-1]
    assert (last["requests"], last["errors"], last["tokens"], last["refused"]) == (2, 1, 35, 3)
    assert day["points"][0]["requests"] == 0
    assert day["points"][0]["p50_ms"] is None
    times = [p["t"] for p in day["points"]]
    assert times == sorted(times)
    week = (await get(gw, "/public/timeseries", range="7d")).json()
    assert (week["bucket"], len(week["points"])) == ("day", 7)
    assert week["points"][-1]["requests"] == 2
    assert (await get(gw, "/public/timeseries", range="30d")).status_code == 422


async def test_providers_and_events(seeded):
    gw, _, _ = seeded
    body = (await get(gw, "/public/providers")).json()
    (mock,) = body["providers"]
    assert mock["name"] == "mock"
    assert mock["health_check"] is True
    assert (mock["requests_24h"], mock["errors_24h"], mock["p50_ms_24h"]) == (1, 0, 100)
    assert {"state", "breaker", "last_latency_ms", "last_seen", "since"} <= mock.keys()
    assert [(e["provider"], e["event"]) for e in body["events"]][0] == ("mock", "down")
    assert set(body["events"][0]) == {"provider", "event", "created_at"}


async def test_requests_page_with_cursor(seeded):
    gw, created, _ = seeded
    first = (await get(gw, "/public/requests", limit=1)).json()
    assert len(first["data"]) == 1
    row = first["data"][0]
    assert row["status"] == "upstream_error"
    assert row["key"].startswith("key-") and len(row["key"]) == 10
    assert set(row) == {
        "id", "created_at", "key", "alias", "provider", "model", "status", "prompt_tokens",
        "completion_tokens", "tokens_estimated", "failovers", "ttft_ms", "total_ms", "gateway_ms",
    }  # fmt: skip
    second = (await get(gw, "/public/requests", limit=1, cursor=first["next_cursor"])).json()
    assert second["data"][0]["status"] == "ok"
    assert second["next_cursor"] is None
    assert (await get(gw, "/public/requests", limit=51)).status_code == 400


async def test_responses_hide_keys_ids_and_details(seeded):
    gw, created, key_hash = seeded
    hidden = [
        OWNER_NAME,
        created["id"],
        created["key_prefix"],
        created["key"],
        key_hash,
        EVENT_DETAIL,
        "secret-event-detail",
        *(value for pair in ROW_IDS for value in pair),
    ]
    for path in ("/public/summary", "/public/timeseries", "/public/providers", "/public/requests"):
        text = (await get(gw, path)).text
        for value in hidden:
            assert value not in text, f"{value} leaked in {path}"


async def test_answers_are_cached_for_a_few_seconds(seeded):
    gw, created, _ = seeded
    before = (await get(gw, "/public/summary")).json()["all_time"]["requests"]
    await sql(INSERT_ROW, "gw_late", "client-late", created["id"], "mock", 1, 1, "ok", 0, 1, 1)
    after = (await get(gw, "/public/summary")).json()["all_time"]["requests"]
    assert before == after == 2


async def test_root_redirects_to_the_dashboard(gateway):
    r = await get(gateway, "/")
    assert r.status_code == 307
    assert r.headers["location"] == "/dashboard/"


async def test_paging_stops_at_the_newest_500_rows(seeded):
    gw, created, _ = seeded
    await sql(
        "insert into usage_records (request_id, key_id, alias, status, total_ms, gateway_ms)"
        " select 'bulk' || g, $1::uuid, 'mock', 'ok', 10, 1 from generate_series(1, 600) g",
        created["id"],
    )
    seen, cursor = [], None
    while True:
        params = {"limit": 50} | ({"cursor": cursor} if cursor else {})
        page = (await get(gw, "/public/requests", **params)).json()
        seen += [r["id"] for r in page["data"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == 500
    assert seen == sorted(seen, reverse=True)


async def post_demo(gw) -> httpx.Response:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        return await client.post(f"{gw.url}/public/demo")


async def test_demo_is_off_without_a_key(gateway):
    r = await post_demo(gateway)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "demo_disabled"


async def test_demo_runs_ten_requests_then_limits_the_address(mock, make_gateway):
    # demo_base_url points at the mock provider, which answers chat requests like the gateway would
    gw = make_gateway(mock.url, demo_key="gw_demo_secret_value", demo_base_url=mock.url)
    first = await post_demo(gw)
    assert first.status_code == 200
    body = first.json()
    assert (body["sent"], body["ok"], body["failed"]) == (10, 10, 0)
    assert body["statuses"] == {"200": 10}
    assert isinstance(body["p50_ms"], int)
    assert "gw_demo_secret_value" not in first.text
    second = await post_demo(gw)
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "demo_limited"
    assert "one run per minute" in second.json()["error"]["message"]
    assert int(second.headers["retry-after"]) > 0


async def test_requests_from_the_key_named_demo_show_as_demo(gateway):
    created = await create_key(gateway, name="demo")
    await sql(INSERT_ROW, "gw_demo_row", "c-demo", created["id"], "mock", 1, 1, "ok", 0, 1, 1)
    row = (await get(gateway, "/public/requests")).json()["data"][0]
    assert row["key"] == "demo"
    assert '"name"' not in (await get(gateway, "/public/requests")).text
