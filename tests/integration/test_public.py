import asyncio
from datetime import UTC, datetime, timedelta

import asyncpg
import httpx
import pytest
import redis

from app.api import public
from app.repositories import demo_runs, public_stats
from app.services import demo
from tests.conftest import HTTP_TIMEOUT, TEST_DB_URL, create_key, usage_rows

pytestmark = pytest.mark.integration
OWNER_NAME = "secret-owner-name"
EVENT_DETAIL = "upstream said: secret-event-detail"
REAL_EVENT_DETAIL = "real upstream broke: real-event-detail"
RUN = "0123456789abcdef"
OLDER_RUN = "fedcba9876543210"


async def sql(query: str, *args):
    conn = await asyncpg.connect(TEST_DB_URL)
    try:
        return await conn.fetch(query, *args)
    finally:
        await conn.close()


async def add_row(key_id: str, client_request_id: str, *, minutes_ago: int = 0, **fields) -> None:
    row = {
        "request_id": f"gw_{key_id}_{client_request_id}",
        "client_request_id": client_request_id,
        "key_id": key_id,
        "alias": "demo-chat",
        "provider": "sim-a",
        "model": "sim-large",
        "prompt_tokens": 10,
        "completion_tokens": 20,
        "status": "ok",
        "total_ms": 100,
        "gateway_ms": 5,
        "created_at": datetime.now(UTC) - timedelta(minutes=minutes_ago),
    } | fields
    marks = ", ".join(f"${i}" for i in range(1, len(row) + 1))
    await sql(f"insert into usage_records ({', '.join(row)}) values ({marks})", *row.values())


async def add_finished_run(key_id: str, run_id: str = RUN, *, minutes_ago: int = 0) -> None:
    ended = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    await sql(
        "insert into last_demo_runs (key_id, run_id, started_at, finished_at, refused_at)"
        " values ($1::uuid, $2, $3, $4, '{1.2, 1.4}')",
        key_id,
        run_id,
        ended - timedelta(seconds=26),
        ended,
    )


async def left_in_usage() -> set[str]:
    return {r["client_request_id"] for r in await sql("select * from usage_records")}


async def get(gw, path: str, **params) -> httpx.Response:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=False) as client:
        return await client.get(f"{gw.url}{path}", params=params)


async def get_page(gw) -> dict:
    r = await get(gw, "/public/page")
    assert r.status_code == 200, r.text
    return r.json()


async def post_demo(gw, address: str = "127.0.0.1") -> httpx.Response:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        return await client.post(f"{gw.url}/public/demo", headers={"X-Forwarded-For": address})


async def wait_until_finished(gw, started_at: str) -> dict:
    """The page's run, once the run that started then is over."""
    for _ in range(100):
        run = (await get_page(gw))["run"]
        if run["started_at"] == started_at and not run["live"]:
            return run
        await asyncio.sleep(0.1)
    raise AssertionError("the example run did not finish")


async def wait_until_none_is_going(gw) -> None:
    async with asyncio.timeout(10):
        while gw.app.state.demo_run is not None:
            await asyncio.sleep(0.05)


@pytest.fixture
async def seeded(mock, make_gateway, tmp_path):
    """The example key has a finished run of two requests, another key has real traffic."""
    providers = tmp_path / "sim-providers.yaml"
    names = ("sim-a", "sim-b", "real-provider")
    providers.write_text(
        "providers:\n"
        + "".join(f"  {name}:\n    base_url: {mock.url}/v1\n" for name in names)
        + "aliases:\n  mock: [{provider: sim-a, model: mock-1}]\n"
    )
    gw = make_gateway(mock.url, providers_file=str(providers))
    gw.demo = await create_key(gw, name="demo")
    gw.real = await create_key(gw, name=OWNER_NAME)
    gw.settings.demo_key = gw.demo["key"]
    await add_finished_run(gw.demo["id"])
    await add_row(gw.demo["id"], f"demo-{RUN}-0-search")
    await add_row(
        gw.demo["id"], f"demo-{RUN}-1-chat-app", provider="sim-b", status="upstream_error",
        failovers=1, total_ms=300, completion_tokens=0,
    )  # fmt: skip
    # The same request id as in the run, sent with another key.
    await add_row(
        gw.real["id"], f"demo-{RUN}-2-search", provider="real-provider", prompt_tokens=7_777_777,
    )  # fmt: skip
    event = "insert into provider_events (provider, event, detail) values ($1, 'down', $2)"
    await sql(event, "sim-a", EVENT_DETAIL)
    await sql(event, "real-provider", REAL_EVENT_DETAIL)
    return gw


async def test_the_page_shows_the_last_finished_run_and_its_requests(seeded):
    run = (await get_page(seeded))["run"]
    assert (run["live"], run["total"], run["refused_at"]) == (False, 45, [1.2, 1.4])
    took = datetime.fromisoformat(run["finished_at"]) - datetime.fromisoformat(run["started_at"])
    assert took == timedelta(seconds=26)
    newest, oldest = run["requests"]
    assert (newest["n"], newest["app"], newest["status"]) == (1, "chat-app", "upstream_error")
    assert (oldest["n"], oldest["app"], oldest["provider"]) == (0, "search", "sim-a")
    assert set(oldest) == {
        "n", "created_at", "app", "alias", "provider", "model", "status", "prompt_tokens",
        "completion_tokens", "tokens_estimated", "failovers", "total_ms", "gateway_ms",
    }  # fmt: skip


async def test_a_run_from_last_week_is_still_there(seeded):
    await sql("update usage_records set created_at = created_at - interval '7 days'")
    for _ in range(2):
        seeded.app.state.public_cache.clear()
        assert len((await get_page(seeded))["run"]["requests"]) == 2


async def test_single_requests_are_not_counted_in_the_run(seeded):
    await add_row(seeded.demo["id"], f"demo-{OLDER_RUN}-0-visitor")
    assert len((await get_page(seeded))["run"]["requests"]) == 2


async def test_after_30_minutes_only_the_last_finished_run_is_left(seeded):
    demo_id, real_id = seeded.demo["id"], seeded.real["id"]
    old = {"minutes_ago": 31}
    await sql("update usage_records set created_at = created_at - interval '2 hours'")
    await add_row(demo_id, f"demo-{OLDER_RUN}-3-search", **old)
    await add_row(demo_id, "demo-00000000000000aa-0-visitor", **old)
    await add_row(demo_id, "demo-00000000000000bb-0-visitor")
    await add_row(real_id, "real-1", **old)
    await sql(
        "insert into refused_requests (minute, key_id, status, count)"
        " select now() - interval '31 minutes', id, 'rate_limited', 3 from api_keys"
    )
    await get_page(seeded)
    assert await left_in_usage() == {
        f"demo-{RUN}-0-search",
        f"demo-{RUN}-1-chat-app",
        f"demo-{RUN}-2-search",
        "demo-00000000000000bb-0-visitor",
        "real-1",
    }
    refusals = await sql("select key_id::text from refused_requests")
    assert [r["key_id"] for r in refusals] == [real_id]


async def test_old_rows_go_too_when_no_run_ever_finished(gateway):
    created = await create_key(gateway, name="demo")
    gateway.settings.demo_key = created["key"]
    await add_row(created["id"], "demo-00000000000000aa-0-visitor", minutes_ago=31)
    await add_row(created["id"], "demo-00000000000000bb-0-visitor", minutes_ago=29)
    await get_page(gateway)
    assert await left_in_usage() == {"demo-00000000000000bb-0-visitor"}


async def test_sending_a_request_clears_old_rows_too(seeded):
    """So the rows stay few even when nobody opens the page."""
    seeded.settings.demo_base_url = seeded.url
    await add_row(seeded.demo["id"], "demo-00000000000000aa-0-visitor", minutes_ago=31)
    r = await try_case(seeded, "wrong_key")
    assert r.status_code == 200, r.text
    assert "demo-00000000000000aa-0-visitor" not in await left_in_usage()


async def test_without_a_run_the_page_says_so_and_still_has_the_limits(gateway):
    created = await create_key(gateway, name="demo")
    gateway.settings.demo_key = created["key"]
    page = await get_page(gateway)
    assert page["run"] is None
    assert page["limits"]["rpm"] == 1000


async def test_without_an_example_key_the_page_is_empty_even_with_real_traffic(gateway):
    real = await create_key(gateway, name="someone")
    await add_finished_run(real["id"])
    await add_row(real["id"], f"demo-{RUN}-0-search")
    page = await get_page(gateway)
    assert (page["run"], page["limits"]) == (None, None)


async def test_a_new_example_key_does_not_show_the_run_of_the_old_one(seeded):
    seeded.settings.demo_key = (await create_key(seeded, name="demo"))["key"]
    assert (await get_page(seeded))["run"] is None


async def test_the_page_has_the_example_keys_own_limits(seeded):
    await sql(
        "update api_keys set rpm_limit = 41, tpm_limit = 4200, daily_tokens = 43000,"
        " user_rpm_limit = 4 where id = $1::uuid",
        seeded.demo["id"],
    )
    page = await get_page(seeded)
    assert page["limits"] == {"rpm": 41, "tpm": 4200, "daily_tokens": 43000, "user_rpm": 4}
    assert page["try_limits"] == {
        "per_address_rpm": public.TRIES_PER_ADDRESS,
        "all_visitors_rpm": demo.TRIES_PER_MINUTE,
    }


async def test_providers_and_events_are_only_the_simulated_ones(seeded):
    page = await get_page(seeded)
    assert page["providers"] == [
        {"name": "sim-a", "breaker": "closed"},
        {"name": "sim-b", "breaker": "closed"},
    ]
    assert [(e["provider"], e["event"]) for e in page["events"]] == [("sim-a", "down")]
    assert set(page["events"][0]) == {"provider", "event", "created_at"}


async def test_the_page_hides_real_traffic_keys_ids_and_details(seeded):
    text = (await get(seeded, "/public/page")).text
    hashes = [r["key_hash"] for r in await sql("select key_hash from api_keys")]
    keys = [k[name] for k in (seeded.demo, seeded.real) for name in ("id", "key", "key_prefix")]
    details = [EVENT_DETAIL, REAL_EVENT_DETAIL, OWNER_NAME, "real-provider", "7777777"]
    for value in [*hashes, *keys, *details, RUN, "gw_"]:
        assert value not in text, f"{value} leaked"


async def test_answers_are_cached_for_a_few_seconds(seeded):
    assert len((await get_page(seeded))["run"]["requests"]) == 2
    await add_row(seeded.demo["id"], f"demo-{RUN}-9-search")
    assert len((await get_page(seeded))["run"]["requests"]) == 2


@pytest.mark.parametrize("method", ["GET", "HEAD"])
async def test_root_redirects_to_the_dashboard(gateway, method):
    """A link checker may only send HEAD."""
    async with httpx.AsyncClient() as client:
        r = await client.request(method, f"{gateway.url}/")
    assert r.status_code == 307
    assert r.headers["location"] == "/dashboard/"


async def test_demo_is_off_without_a_key(gateway):
    r = await post_demo(gateway)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "demo_disabled"


@pytest.fixture
def quick_runs(monkeypatch):
    monkeypatch.setattr(demo, "SPREAD_S", 0.5)
    monkeypatch.setattr(demo, "SETTLE_S", 0.3)


@pytest.fixture
def demo_settings(mock, tmp_path) -> dict:
    providers = tmp_path / "demo-providers.yaml"
    providers.write_text(
        f"providers:\n  sim-a:\n    base_url: {mock.url}/v1\n    first_token_timeout_s: 2\n"
        "aliases:\n  demo-fast: [{provider: sim-a, model: sim-small}]\n"
        "  demo-chat: [{provider: sim-a, model: sim-large}]\n"
        "  demo-long: [{provider: sim-a, model: sim-xl}]\n"
    )
    return {"providers_file": str(providers), "trust_x_forwarded_for": True}


@pytest.fixture
async def with_runs(mock, make_gateway, demo_settings, quick_runs):
    """A gateway that can play example runs. An address is taken from X-Forwarded-For."""
    gw = make_gateway(mock.url, **demo_settings)
    gw.demo = await create_key(gw, name="demo")
    gw.settings.demo_key = gw.demo["key"]
    gw.settings.demo_base_url = gw.url
    return gw


async def test_a_run_is_live_on_the_page_and_then_stays_as_the_last_run(with_runs):
    started = await post_demo(with_runs)
    assert started.status_code == 200, started.text
    assert with_runs.demo["key"] not in started.text
    run = started.json()
    assert (run["live"], run["total"], run["finished_at"]) == (True, 45, None)
    during = (await get_page(with_runs))["run"]
    assert (during["live"], during["started_at"]) == (True, run["started_at"])

    done = await wait_until_finished(with_runs, run["started_at"])
    assert (done["refused_at"], len(done["requests"])) == ([], 45)
    assert {r["n"] for r in done["requests"]} == set(range(45))
    assert {r["app"] for r in done["requests"]} <= set(demo.APPS)
    assert {r["alias"] for r in done["requests"]} <= {"demo-fast", "demo-chat", "demo-long"}

    again = await post_demo(with_runs)
    assert (again.status_code, again.json()["error"]["code"]) == (429, "demo_limited")
    assert int(again.headers["retry-after"]) > 0


async def test_the_run_says_when_a_limit_refused_a_request(with_runs):
    await sql("update api_keys set user_rpm_limit = 4 where id = $1::uuid", with_runs.demo["id"])
    run = await wait_until_finished(with_runs, (await post_demo(with_runs)).json()["started_at"])
    refused = run["refused_at"]
    assert len(refused) >= demo.BURST - 4
    assert len(run["requests"]) + len(refused) == 45
    assert refused == sorted(refused)
    assert refused[0] >= 0
    assert refused[-1] < demo.SPREAD_S + 5


async def test_the_last_run_stays_until_a_newer_one_has_finished(with_runs):
    key_id = with_runs.demo["id"]
    await add_finished_run(key_id, OLDER_RUN, minutes_ago=90)
    await add_row(key_id, f"demo-{OLDER_RUN}-0-search", minutes_ago=90)
    assert len((await get_page(with_runs))["run"]["requests"]) == 1

    run = (await post_demo(with_runs)).json()
    await get_page(with_runs)
    assert f"demo-{OLDER_RUN}-0-search" in await left_in_usage()

    await wait_until_finished(with_runs, run["started_at"])
    with_runs.app.state.public_cache.clear()
    await get_page(with_runs)
    left = await left_in_usage()
    assert f"demo-{OLDER_RUN}-0-search" not in left
    assert len(left) == 45


async def test_two_visitors_at_the_same_time_watch_the_same_run(with_runs):
    first, second = await asyncio.gather(
        post_demo(with_runs, "10.0.0.1"), post_demo(with_runs, "10.0.0.2")
    )
    assert (first.status_code, second.status_code) == (200, 200)
    assert first.json()["started_at"] == second.json()["started_at"]
    await wait_until_finished(with_runs, first.json()["started_at"])
    assert len(await left_in_usage()) == 45


async def test_watching_a_run_does_not_use_up_a_visitors_own_run(with_runs):
    run = (await post_demo(with_runs, "10.0.0.1")).json()
    joined = await post_demo(with_runs, "10.0.0.2")
    assert joined.json()["started_at"] == run["started_at"]
    await wait_until_finished(with_runs, run["started_at"])
    own = await post_demo(with_runs, "10.0.0.2")
    assert own.status_code == 200
    assert own.json()["started_at"] != run["started_at"]
    await wait_until_finished(with_runs, own.json()["started_at"])


async def test_all_visitors_together_have_a_limit_on_runs_per_day(with_runs, monkeypatch):
    monkeypatch.setattr(demo, "RUNS_PER_DAY", 0)
    r = await post_demo(with_runs)
    assert (r.status_code, r.json()["error"]["code"]) == (429, "demo_limited")
    assert with_runs.app.state.demo_run is None


async def test_a_run_cut_off_by_a_restart_leaves_the_one_before_on_the_page(
    with_runs, make_gateway, mock, demo_settings, monkeypatch
):
    await add_finished_run(with_runs.demo["id"], OLDER_RUN)
    await add_row(with_runs.demo["id"], f"demo-{OLDER_RUN}-0-search")
    monkeypatch.setattr(demo, "SPREAD_S", 30.0)
    cut_off = (await post_demo(with_runs, "10.0.0.1")).json()
    await usage_rows(3, key_id=with_runs.demo["id"])
    await asyncio.to_thread(with_runs.stop)

    after = make_gateway(mock.url, demo_key=with_runs.demo["key"], **demo_settings)
    after.settings.demo_base_url = after.url
    run = (await get_page(after))["run"]
    assert (run["live"], len(run["requests"])) == (False, 1)
    assert run["started_at"] != cut_off["started_at"]
    monkeypatch.setattr(demo, "SPREAD_S", 0.5)
    next_run = await post_demo(after, "10.0.0.2")
    assert next_run.status_code == 200
    await wait_until_finished(after, next_run.json()["started_at"])


async def test_a_run_that_was_refused_completely_does_not_replace_the_last_one(with_runs):
    """That happens when the example key has used up its daily budget."""
    key_id = with_runs.demo["id"]
    await add_finished_run(key_id, OLDER_RUN)
    await add_row(key_id, f"demo-{OLDER_RUN}-0-search", prompt_tokens=1000)
    await sql("update api_keys set daily_tokens = 1000 where id = $1::uuid", key_id)

    assert (await post_demo(with_runs)).status_code == 200
    refused = with_runs.app.state.demo_run
    await wait_until_none_is_going(with_runs)
    assert len(refused.refused_at) == 45
    run = (await get_page(with_runs))["run"]
    assert (run["live"], run["refused_at"], len(run["requests"])) == (False, [1.2, 1.4], 1)


async def test_a_run_that_cannot_be_saved_does_not_block_the_next_one(with_runs, monkeypatch):
    async def broken(*args):
        raise asyncpg.InterfaceError("down")

    monkeypatch.setattr(demo_runs, "save", broken)
    assert (await post_demo(with_runs, "10.0.0.1")).status_code == 200
    await wait_until_none_is_going(with_runs)
    assert (await get_page(with_runs))["run"] is None
    assert (await post_demo(with_runs, "10.0.0.2")).json()["live"] is True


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
    mock.set_behaviour(model_error_rates={"sim-broken": 1})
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
    (row,) = await usage_rows(1)
    assert row["client_request_id"].endswith("-0-visitor")
    assert row["failovers"] == 1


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


async def test_a_refused_try_shows_the_same_answer_as_the_printed_command(with_sims):
    """The page prints the command next to the answer, so a visitor can compare the two."""
    for case, key in (("unknown_model", with_sims.settings.demo_key), ("wrong_key", "gw_wrong")):
        shown = (await try_case(with_sims, case)).json()
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            headers = {"Authorization": f"Bearer {key}"}
            url = f"{with_sims.url}/v1/chat/completions"
            by_hand = await client.post(url, json=shown["request"], headers=headers)
        assert (shown["status"], shown["body"]) == (by_hand.status_code, by_hand.json())


async def test_repeating_the_broken_provider_opens_its_breaker_and_then_skips_it(with_sims):
    failures = with_sims.settings.breaker_failures
    answers = [(await try_case(with_sims, "failover")).json() for _ in range(failures + 1)]
    assert {a["headers"]["x-gateway-provider"] for a in answers} == {"sim-b"}
    failovers = [a["headers"]["x-gateway-failovers"] for a in answers]
    assert failovers == ["1"] * failures + ["0"]
    (first, _) = (await get_page(with_sims))["providers"]
    assert (first["name"], first["breaker"]) == ("sim-a", "open")

    breaker = with_sims.app.state.provider_status.breakers["sim-a"]
    breaker.opened_at -= breaker.cooldown_s
    (first, _) = (await get_page(with_sims))["providers"]
    assert first["breaker"] == "half_open", "the wait is over, although no request came"
