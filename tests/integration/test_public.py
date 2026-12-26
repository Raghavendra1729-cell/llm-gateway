import asyncio
import json
import re
from datetime import datetime, timedelta
from itertools import pairwise

import asyncpg
import httpx
import pytest
import redis

from app.api import public
from app.repositories import public_stats
from app.services import demo
from tests.conftest import HTTP_TIMEOUT, TEST_DB_URL, TEST_REDIS_URL, create_key, usage_rows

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


REAL_ROW = ("gw_real_row_77", "client-real-row-77")
REAL_EVENT_DETAIL = "real upstream broke: real-event-detail"


async def seed(demo_id: str, real_id: str) -> None:
    (one, client_one), (two, client_two) = ROW_IDS
    await sql(INSERT_ROW, one, client_one, demo_id, "sim-a", 10, 20, "ok", 1, 40, 100)
    await sql(INSERT_ROW, two, client_two, demo_id, "sim-b", 5, 0, "upstream_error", 0, None, 300)
    await sql(
        INSERT_ROW, *REAL_ROW[:1], REAL_ROW[1], real_id, "real-provider", 777, 888, "ok", 0, 9, 9
    )
    refusal = (
        "insert into refused_requests (minute, key_id, status, count)"
        " values (date_trunc('minute', now()), $1::uuid, 'rate_limited', $2)"
    )
    await sql(refusal, demo_id, 3)
    await sql(refusal, real_id, 999)
    event = "insert into provider_events (provider, event, detail) values ($1, 'down', $2)"
    await sql(event, "sim-a", EVENT_DETAIL)
    await sql(event, "hf", REAL_EVENT_DETAIL)


@pytest.fixture
async def seeded(mock, make_gateway, tmp_path):
    providers = tmp_path / "sim-providers.yaml"
    providers.write_text(
        "providers:\n"
        + "".join(
            f"  {name}:\n    base_url: {mock.url}/v1\n    health_url: {mock.url}/health\n"
            for name in ("sim-a", "sim-b", "real-provider")
        )
        + "aliases:\n  mock: [{provider: sim-a, model: mock-1}]\n"
    )
    gw = make_gateway(mock.url, providers_file=str(providers))
    created = await create_key(gw, name="demo")
    gw.settings.demo_key = created["key"]
    real = await create_key(gw, name=OWNER_NAME)
    key_hash = (await sql("select key_hash from api_keys where name = 'demo'"))[0]["key_hash"]
    await seed(created["id"], real["id"])
    gw.real = real
    return gw, created, key_hash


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
    assert window["by_provider"] == {"sim-a": 1, "sim-b": 1}
    assert body["refused"]["rate_limited"] == 3
    assert body["refused"]["budget_exceeded"] == 0
    assert body["refused_total"] == 3


async def test_empty_summary_has_nulls_not_errors(gateway):
    body = (await get(gateway, "/public/summary")).json()
    assert body["window"]["requests"] == 0
    assert body["window"]["success_rate"] is None
    assert body["window"]["p50_ms"] is None
    assert body["all_time"]["first_request_at"] is None


async def test_summary_shows_the_demo_keys_own_limits_and_nothing_else_about_it(seeded):
    gw, created, key_hash = seeded
    await sql(
        "update api_keys set rpm_limit = 41, tpm_limit = 4200, daily_tokens = 43000,"
        " user_rpm_limit = 4 where id = $1::uuid",
        created["id"],
    )
    r = await get(gw, "/public/summary")
    body = r.json()
    assert body["limits"] == {"rpm": 41, "tpm": 4200, "daily_tokens": 43000, "user_rpm": 4}
    assert body["try_limits"] == {
        "per_address_rpm": public.TRIES_PER_ADDRESS,
        "all_visitors_rpm": demo.TRIES_PER_MINUTE,
    }
    for value in (created["id"], created["key"], created["key_prefix"], key_hash):
        assert value not in r.text


async def test_summary_without_a_demo_key_has_no_limits_even_with_other_keys(gateway):
    await create_key(gateway, name="someone")
    assert (await get(gateway, "/public/summary")).json()["limits"] is None


async def test_timeseries_has_every_slot_while_requests_arrive(seeded):
    gw, _, _ = seeded
    body = (await get(gw, "/public/timeseries")).json()
    points = body["points"]
    assert (body["bucket_s"], len(points)) == (5, 24)
    assert sum(p["requests"] for p in points[-2:]) == 2
    assert sum(p["errors"] for p in points[-2:]) == 1
    assert points[0] == {**points[0], "requests": 0, "errors": 0, "p50_ms": None, "p95_ms": None}
    times = [datetime.fromisoformat(p["t"]) for p in points]
    assert {b - a for a, b in pairwise(times)} == {timedelta(seconds=5)}


async def test_timeseries_keeps_showing_a_run_that_ended_minutes_ago(seeded):
    gw, _, _ = seeded
    await sql("update usage_records set created_at = created_at - interval '10 minutes'")
    points = (await get(gw, "/public/timeseries")).json()["points"]
    assert sum(p["requests"] for p in points) == 2


async def test_providers_and_events_are_only_the_simulated_ones(seeded):
    gw, _, _ = seeded
    body = (await get(gw, "/public/providers")).json()
    first, second = body["providers"]
    assert (first["name"], second["name"]) == ("sim-a", "sim-b")
    assert first["health_check"] is True
    assert (first["requests_24h"], first["errors_24h"], first["p50_ms_24h"]) == (1, 0, 100)
    assert (second["requests_24h"], second["errors_24h"]) == (1, 1)
    assert {"state", "breaker", "last_latency_ms", "last_seen", "since"} <= first.keys()
    assert [(e["provider"], e["event"]) for e in body["events"]] == [("sim-a", "down")]
    assert set(body["events"][0]) == {"provider", "event", "created_at"}


async def test_requests_page_with_cursor(seeded):
    gw, created, _ = seeded
    first = (await get(gw, "/public/requests", limit=1)).json()
    assert len(first["data"]) == 1
    row = first["data"][0]
    assert row["status"] == "upstream_error"
    assert row["key"] == "demo"
    assert row["app"] is None
    assert set(row) == {
        "id", "created_at", "key", "alias", "provider", "model", "status", "prompt_tokens",
        "completion_tokens", "tokens_estimated", "failovers", "ttft_ms", "total_ms", "gateway_ms",
        "app",
    }  # fmt: skip
    second = (await get(gw, "/public/requests", limit=1, cursor=first["next_cursor"])).json()
    assert second["data"][0]["status"] == "ok"
    assert second["next_cursor"] is None
    assert (await get(gw, "/public/requests", limit=51)).status_code == 400


async def test_real_traffic_never_shows_up(seeded):
    gw, created, key_hash = seeded
    real = gw.real
    real_hash = (await sql("select key_hash from api_keys where name = $1", OWNER_NAME))[0][
        "key_hash"
    ]
    hidden = [
        real["id"],
        real["key_prefix"],
        real["key"],
        real_hash,
        REAL_EVENT_DETAIL,
        "real-provider",
        *REAL_ROW,
    ]
    for path in ("/public/summary", "/public/timeseries", "/public/providers", "/public/requests"):
        text = (await get(gw, path)).text
        for value in hidden:
            assert value not in text, f"{value} leaked in {path}"
    summary = (await get(gw, "/public/summary")).json()
    assert summary["all_time"] == {
        "requests": 2,
        "tokens": 35,
        "first_request_at": summary["all_time"]["first_request_at"],
    }
    assert summary["refused_total"] == 3
    assert [m["model"] for m in summary["window"]["tokens_by_model"]] == ["mock-1"]
    rows = (await get(gw, "/public/requests", limit=50)).json()["data"]
    assert len(rows) == 2


async def test_without_a_demo_key_everything_is_empty(gateway):
    real = await create_key(gateway, name="someone")
    await sql(INSERT_ROW, "gw_r", "c-r", real["id"], "mock", 5, 5, "ok", 0, 1, 1)
    summary = (await get(gateway, "/public/summary")).json()
    assert summary["all_time"]["requests"] == 0
    assert summary["window"]["requests"] == 0
    assert summary["window"]["tokens_by_model"] == []
    assert (await get(gateway, "/public/requests")).json()["data"] == []
    assert (await get(gateway, "/public/timeseries")).json()["points"][-1]["requests"] == 0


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


async def post_demo(gw, **body) -> httpx.Response:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        return await client.post(f"{gw.url}/public/demo", json=body or None)


async def test_demo_is_off_without_a_key(gateway):
    r = await post_demo(gateway)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "demo_disabled"


async def test_summary_lists_tokens_by_model(seeded):
    gw, _, _ = seeded
    models = (await get(gw, "/public/summary")).json()["window"]["tokens_by_model"]
    assert models == [{"model": "mock-1", "prompt_tokens": 15, "completion_tokens": 20}]


async def wait_finished(gw, run_id: str) -> dict:
    for _ in range(100):
        progress = (await get(gw, f"/public/demo/{run_id}")).json()
        if progress["finished"]:
            return progress
        await asyncio.sleep(0.1)
    raise AssertionError("the demo run did not finish")


async def test_demo_run_starts_at_once_and_the_next_run_deletes_it(
    mock, make_gateway, tmp_path, monkeypatch
):
    monkeypatch.setattr(demo, "SPREAD_S", 0.5)
    providers = tmp_path / "demo-providers.yaml"
    providers.write_text(
        f"providers:\n  mock:\n    base_url: {mock.url}/v1\n    first_token_timeout_s: 2\n"
        "aliases:\n  demo-fast: [{provider: mock, model: sim-small}]\n"
        "  demo-chat: [{provider: mock, model: sim-large}]\n"
        "  demo-long: [{provider: mock, model: sim-xl}]\n"
    )
    gw = make_gateway(mock.url, providers_file=str(providers), demo_key="placeholder")
    demo_key = await create_key(gw, name="demo", rpm_limit=1000)
    other = await create_key(gw, name="someone")
    gw.settings.demo_key = demo_key["key"]
    gw.settings.demo_base_url = gw.url

    first = await post_demo(gw)
    assert first.status_code == 200, first.text
    run = first.json()
    assert set(run) == {"run_id", "total", "expires_in_s"}
    assert (run["total"], run["expires_in_s"], len(run["run_id"])) == (45, 1800, 16)
    assert demo_key["key"] not in first.text
    done = await wait_finished(gw, run["run_id"])
    assert (done["sent"], done["ok"], done["failed"], done["refused"]) == (45, 45, 0, 0)

    rows = await usage_rows(45, key_id=demo_key["id"])
    ids = {r["client_request_id"] for r in rows}
    parts = [re.fullmatch(r"(demo-[0-9a-f]{16}-\d+)-([a-z-]+)", i) for i in ids]
    assert {p.group(1) for p in parts} == {f"demo-{run['run_id']}-{n}" for n in range(45)}
    assert {p.group(2) for p in parts} <= set(demo.APPS)
    assert {r["alias"] for r in rows} <= {"demo-fast", "demo-chat", "demo-long"}

    page = (await get(gw, "/public/requests", limit=50)).json()
    assert {r["app"] for r in page["data"]} <= set(demo.APPS)
    assert all(r["app"] for r in page["data"])
    assert run["run_id"] not in json.dumps(page)

    limited = await post_demo(gw)
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "demo_limited"
    assert int(limited.headers["retry-after"]) > 0

    # Same client request id, another key: it must survive the delete.
    await sql(
        INSERT_ROW, "gw_keep", f"demo-{run['run_id']}-0", other["id"], "mock", 1, 1, "ok", 0, 1, 1
    )
    client = redis.Redis.from_url(TEST_REDIS_URL)
    client.delete("demo:ip:127.0.0.1")
    client.close()
    second = await post_demo(gw, previous_run_id=run["run_id"])
    assert second.status_code == 200
    assert second.json()["run_id"] != run["run_id"]
    await wait_finished(gw, second.json()["run_id"])
    left = await sql(
        "select key_id::text, client_request_id from usage_records where client_request_id like $1",
        f"demo-{run['run_id']}-%",
    )
    assert [(r["key_id"], r["client_request_id"]) for r in left] == [
        (other["id"], f"demo-{run['run_id']}-0")
    ]


async def test_progress_of_an_unknown_run_is_404(gateway):
    for run_id in ("0123456789abcdef", "nope", "../etc"):
        r = await get(gateway, f"/public/demo/{run_id}")
        assert r.status_code == 404


async def test_old_demo_rows_are_deleted_when_the_summary_loads(gateway):
    demo_key = await create_key(gateway, name="demo")
    gateway.settings.demo_key = demo_key["key"]
    other = await create_key(gateway, name="someone")
    for name, key in (("gw_demo_old", demo_key), ("gw_other_old", other)):
        await sql(INSERT_ROW, name, name, key["id"], "mock", 1, 1, "ok", 0, 1, 1)
    await sql("update usage_records set created_at = now() - interval '2 hours'")
    await sql(INSERT_ROW, "gw_demo_new", "c-new", demo_key["id"], "mock", 1, 1, "ok", 0, 1, 1)
    await get(gateway, "/public/summary")
    left = await sql("select request_id from usage_records order by id")
    assert [r["request_id"] for r in left] == ["gw_other_old", "gw_demo_new"]


async def test_paged_requests_do_not_grow_the_public_cache(seeded):
    gw, _, _ = seeded
    assert (await get(gw, "/public/requests")).status_code == 200
    before = set(gw.app.state.public_cache.entries)
    assert "requests" in before
    for cursor in (1, 2, 3, 4, 5):
        assert (await get(gw, "/public/requests", cursor=cursor)).status_code == 200
    assert (await get(gw, "/public/requests", limit=10)).status_code == 200
    assert set(gw.app.state.public_cache.entries) == before


async def test_requests_cursor_past_bigint_is_rejected(gateway):
    assert (await get(gateway, "/public/requests", cursor=2**63)).status_code == 400


@pytest.fixture
async def with_sims(mock, make_gateway, tmp_path):
    """sim-a cannot serve sim-broken, sim-b can serve everything, and the demo key is set."""
    providers = tmp_path / "try.yaml"
    sims = "".join(f"  {name}:\n    base_url: {mock.url}/v1\n" for name in ("sim-a", "sim-b"))
    providers.write_text(
        f"providers:\n{sims}aliases:\n"
        "  demo-fast: [{provider: sim-a, model: sim-small}]\n"
        "  demo-failover: [{provider: sim-a, model: sim-broken}, {provider: sim-b, model: s}]\n"
    )
    mock.set_behaviour(broken_models=["sim-broken"])
    gw = make_gateway(mock.url, providers_file=str(providers))
    gw.settings.demo_key = (await create_key(gw, name="demo"))["key"]
    gw.settings.demo_base_url = gw.url
    return gw


async def try_case(gw, case: str) -> httpx.Response:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        return await client.post(f"{gw.url}/public/try", json={"case": case})


@pytest.mark.parametrize(
    ("case", "status", "code"),
    [
        ("answer", 200, None),
        ("unknown_model", 400, "invalid_request"),
        ("wrong_key", 401, "invalid_api_key"),
    ],
)
async def test_try_returns_what_a_caller_would_get(with_sims, case, status, code):
    r = await try_case(with_sims, case)
    assert r.status_code == 200
    shown = r.json()
    assert shown["status"] == status
    assert shown["body"].get("error", {}).get("code") == code
    assert with_sims.settings.demo_key not in r.text


async def test_try_failover_is_answered_by_the_second_provider(with_sims):
    shown = (await try_case(with_sims, "failover")).json()
    assert shown["status"] == 200
    assert shown["headers"]["x-gateway-provider"] == "sim-b"
    assert shown["headers"]["x-gateway-failovers"] == "1"
    await usage_rows(1)
    row = (await get(with_sims, "/public/requests")).json()["data"][0]
    assert (row["app"], row["failovers"]) == ("visitor", 1)


@pytest.mark.parametrize("case", ["answer", "failover"])
async def test_try_returns_the_recorded_timing_of_that_request(with_sims, mock, case):
    mock.set_behaviour(latency_ms=60)
    shown = (await try_case(with_sims, case)).json()
    (row,) = await usage_rows(1)
    assert shown["gateway_ms"] == row["gateway_ms"]
    assert shown["provider_ms"] == row["total_ms"] - row["gateway_ms"]
    assert shown["provider_ms"] >= 60
    assert set(shown) == {
        "request", "status", "took_ms", "headers", "body", "gateway_ms", "provider_ms",
    }  # fmt: skip


async def test_a_try_every_provider_failed_still_has_its_timing(with_sims, mock):
    mock.set_behaviour(down=True)
    shown = (await try_case(with_sims, "answer")).json()
    assert shown["status"] == 502
    assert shown["gateway_ms"] is not None
    assert shown["provider_ms"] is not None


@pytest.mark.parametrize("case", ["unknown_model", "wrong_key"])
async def test_a_refused_try_has_no_timing(with_sims, case):
    shown = (await try_case(with_sims, case)).json()
    assert (shown["gateway_ms"], shown["provider_ms"]) == (None, None)


async def test_a_try_is_still_answered_when_its_timing_cannot_be_read(with_sims, monkeypatch):
    async def broken(*args):
        raise asyncpg.InterfaceError("down")

    monkeypatch.setattr(public_stats, "request_timing", broken)
    shown = (await try_case(with_sims, "answer")).json()
    assert (shown["status"], shown["gateway_ms"]) == (200, None)


async def test_try_is_limited_per_address_and_refuses_unknown_cases(with_sims):
    assert (await try_case(with_sims, "drop table")).status_code == 400
    codes = [(await try_case(with_sims, "wrong_key")).status_code for _ in range(11)]
    assert codes == [200] * 10 + [429]


async def test_try_is_off_without_a_demo_key(gateway):
    r = await try_case(gateway, "answer")
    assert (r.status_code, r.json()["error"]["code"]) == (503, "demo_disabled")


async def test_all_visitors_together_have_a_limit_on_single_requests(with_sims, monkeypatch):
    monkeypatch.setattr(demo, "TRIES_PER_MINUTE", 0)
    r = await try_case(with_sims, "answer")
    assert (r.status_code, r.json()["error"]["code"]) == (429, "demo_limited")
    assert 1 <= int(r.headers["retry-after"]) <= 60


async def test_try_refuses_when_redis_cannot_check_the_limit(with_sims, monkeypatch):
    async def broken(*args):
        raise redis.exceptions.ConnectionError("down")

    monkeypatch.setattr(with_sims.app.state.redis, "incr", broken)
    r = await try_case(with_sims, "answer")
    assert (r.status_code, r.json()["error"]["code"]) == (503, "demo_unavailable")


async def test_only_a_try_that_leaves_a_row_clears_the_cached_numbers_and_not_each_time(with_sims):
    cached = with_sims.app.state.public_cache.entries

    async def is_cleared_by(case: str) -> bool:
        await get(with_sims, "/public/summary")
        assert "summary" in cached
        assert (await try_case(with_sims, case)).status_code == 200
        return "summary" not in cached

    assert not await is_cleared_by("wrong_key")
    assert not await is_cleared_by("unknown_model")
    assert await is_cleared_by("answer")
    assert not await is_cleared_by("answer")


async def test_the_public_error_names_only_example_models(with_sims):
    with_sims.app.state.providers.aliases["main"] = []
    message = (await try_case(with_sims, "unknown_model")).json()["body"]["error"]["message"]
    assert message == "unknown model: gpt-4o. This gateway has: demo-failover, demo-fast"


async def test_repeating_the_broken_provider_opens_its_breaker_and_then_skips_it(with_sims):
    failures = with_sims.settings.breaker_failures
    answers = [(await try_case(with_sims, "failover")).json() for _ in range(failures + 1)]
    assert {a["headers"]["x-gateway-provider"] for a in answers} == {"sim-b"}
    failovers = [a["headers"]["x-gateway-failovers"] for a in answers]
    assert failovers == ["1"] * failures + ["0"]
    (first, _) = (await get(with_sims, "/public/providers")).json()["providers"]
    assert (first["name"], first["breaker"]) == ("sim-a", "open")
