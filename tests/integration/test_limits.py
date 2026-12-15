import asyncio
import socket
import threading
import time
from collections import Counter
from contextlib import contextmanager

import asyncpg
import httpx
import pytest
from redis.asyncio import Redis

from app.services.chat import Call
from app.services.limiter import SETTLE_LUA, Limiter
from app.services.status import ProviderStatus
from tests.conftest import (
    ADMIN_KEY,
    HTTP_TIMEOUT,
    TEST_DB_URL,
    TEST_REDIS_URL,
    chat_body,
    create_key,
    post,
    usage_rows,
)
from tests.integration.test_concurrency import burst

pytestmark = pytest.mark.integration


async def test_limit_headers_present(gateway):
    key = (await create_key(gateway, rpm_limit=10))["key"]
    r = await post(gateway, key)
    assert r.headers["x-ratelimit-remaining-requests"] == "9"
    assert "x-ratelimit-remaining-tokens" in r.headers


async def test_key_rpm_429_with_retry_after(gateway):
    key = (await create_key(gateway, rpm_limit=2))["key"]
    assert (await post(gateway, key)).status_code == 200
    assert (await post(gateway, key)).status_code == 200
    r = await post(gateway, key)
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limit_exceeded"
    assert r.json()["error"]["type"] == "rate_limit"
    assert 1 <= int(r.headers["retry-after"]) <= 30
    assert len(await usage_rows(2)) == 2


async def test_token_bucket_429_once_reservations_use_up_the_tpm(gateway):
    key = (await create_key(gateway, tpm_limit=300))["key"]
    codes = []
    for _ in range(6):
        r = await post(gateway, key, chat_body(max_tokens=100))
        codes.append(r.status_code)
        if r.status_code == 429:
            break
    assert codes[0] == 200 and codes[-1] == 429, codes
    error = r.json()["error"]
    assert error["code"] == "rate_limit_exceeded"
    assert error["message"] == "token rate limit reached for this key"
    assert int(r.headers["retry-after"]) >= 1


async def test_user_rpm_429_names_the_user_limit(gateway):
    key = (await create_key(gateway, user_rpm_limit=1))["key"]
    assert (await post(gateway, key, chat_body(user="a"))).status_code == 200
    r = await post(gateway, key, chat_body(user="a"))
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "user_rate_limit_exceeded"
    assert "retry-after" in r.headers
    assert (await post(gateway, key, chat_body(user="b"))).status_code == 200
    assert (await post(gateway, key)).status_code == 200


async def test_budget_429_with_retry_after_until_midnight(gateway):
    key = (await create_key(gateway, daily_tokens=300))["key"]
    first = await post(gateway, key, chat_body(max_tokens=100))
    assert first.status_code == 200
    r = await post(gateway, key, chat_body(max_tokens=250))
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "budget_exceeded"
    assert 1 <= int(r.headers["retry-after"]) <= 86400


async def test_rejected_request_takes_nothing_from_other_buckets(gateway):
    key = (await create_key(gateway, rpm_limit=3, daily_tokens=200))["key"]
    assert (await post(gateway, key, chat_body(max_tokens=100))).status_code == 200
    for _ in range(5):
        assert (await post(gateway, key, chat_body(max_tokens=150))).status_code == 429
    ok = await post(gateway, key, chat_body(max_tokens=10))
    assert ok.status_code == 200
    assert ok.headers["x-ratelimit-remaining-requests"] == "1"


async def test_tokens_are_reserved_then_settled_to_actual(gateway):
    key = (await create_key(gateway, tpm_limit=1000))["key"]
    r = await post(gateway, key, chat_body(max_tokens=100))
    used = r.json()["usage"]["total_tokens"]
    remaining = int(r.headers["x-ratelimit-remaining-tokens"])
    assert 1000 - used <= remaining <= 1000
    assert remaining > 1000 - 100


async def test_max_tokens_above_tpm_is_400(gateway):
    key = (await create_key(gateway, tpm_limit=100))["key"]
    r = await post(gateway, key, chat_body(max_tokens=101))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request"


async def test_estimate_above_the_daily_budget_is_400_not_429(gateway):
    key = (await create_key(gateway, daily_tokens=50))["key"]
    r = await post(gateway, key, chat_body(max_tokens=100))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request"
    assert "retry-after" not in r.headers


async def test_tools_count_towards_the_token_estimate(gateway):
    key = (await create_key(gateway, tpm_limit=500))["key"]
    tool = {
        "type": "function",
        "function": {"name": "lookup", "description": "x" * 2400, "parameters": {}},
    }
    r = await post(gateway, key, chat_body(max_tokens=4, tools=[tool]))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request"


async def test_refused_redis_enforces_the_key_rpm_in_process(make_gateway, mock):
    gw = make_gateway(mock.url, redis_url="redis://127.0.0.1:1/0")
    key = (await create_key(gw, rpm_limit=3))["key"]
    answers = [await post(gw, key) for _ in range(5)]
    assert [r.status_code for r in answers] == [200, 200, 200, 429, 429]
    assert answers[3].json()["error"]["code"] == "rate_limit_exceeded"
    assert "x-ratelimit-remaining-tokens" not in answers[0].headers
    assert int(answers[3].headers["retry-after"]) >= 1


async def test_refused_redis_enforces_the_user_limit_in_process(make_gateway, mock):
    gw = make_gateway(mock.url, redis_url="redis://127.0.0.1:1/0")
    key = (await create_key(gw, rpm_limit=1000, user_rpm_limit=1))["key"]
    assert (await post(gw, key, chat_body(user="a"))).status_code == 200
    r = await post(gw, key, chat_body(user="a"))
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "user_rate_limit_exceeded"
    assert int(r.headers["retry-after"]) >= 1
    assert (await post(gw, key, chat_body(user="b"))).status_code == 200


@contextmanager
def silent_server():
    """A TCP server that accepts connections and never answers, like a hung Redis."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(16)
    held = []

    def accept():
        while True:
            try:
                held.append(server.accept()[0])
            except OSError:
                return

    threading.Thread(target=accept, daemon=True).start()
    try:
        yield server.getsockname()[1]
    finally:
        server.close()
        for conn in held:
            conn.close()


async def test_redis_that_never_answers_is_503_then_fast_while_the_guard_is_open(
    make_gateway, mock
):
    with silent_server() as port:
        gw = make_gateway(mock.url, redis_url=f"redis://127.0.0.1:{port}/0?socket_timeout=0.5")
        began = time.monotonic()
        key = (await create_key(gw))["key"]  # the admin login check meets the silent Redis first
        first = await post(gw, key)
        first_took = time.monotonic() - began
        began = time.monotonic()
        second = await post(gw, key)
        second_took = time.monotonic() - began
    for r in (first, second):
        assert r.status_code == 503
        assert r.json()["error"]["code"] == "limiter_unavailable"
        assert 1 <= int(r.headers["retry-after"]) <= gw.settings.redis_retry_s
    assert first_took >= 0.4
    assert second_took < 0.25


async def test_paused_redis_does_not_break_the_exact_limit(gateway):
    key = (await create_key(gateway, rpm_limit=20))["key"]
    began = time.monotonic()
    first, _ = await burst(gateway, key, [None], 15)
    assert all(r.status_code == 200 for r in first)
    admin = Redis.from_url(TEST_REDIS_URL)
    try:
        # Longer than the 2 s socket timeout: the gateway gives up, Redis runs the scripts later.
        await admin.execute_command("CLIENT", "PAUSE", "2500", "WRITE")
        second, _ = await burst(gateway, key, [None], 185)
        await asyncio.sleep(3)
    finally:
        await admin.aclose()
    elapsed = time.monotonic() - began
    codes = Counter(r.status_code for r in second)
    passed = 15 + codes[200]
    assert passed <= 20 + int(elapsed * 20 / 60), dict(codes)
    assert codes[503] > 0 and codes[200] + codes[429] + codes[503] == 185, dict(codes)
    stalled = next(r for r in second if r.status_code == 503)
    assert stalled.json()["error"]["code"] == "limiter_unavailable"
    assert int(stalled.headers["retry-after"]) >= 1


async def test_budget_is_rebuilt_from_postgres_after_redis_loses_its_data(gateway):
    key = (await create_key(gateway, daily_tokens=300))["key"]
    for _ in range(3):
        assert (await post(gateway, key, chat_body(max_tokens=100))).status_code == 200
    used = sum(r["prompt_tokens"] + r["completion_tokens"] for r in await usage_rows(3))
    assert 150 < used < 300
    redis = Redis.from_url(TEST_REDIS_URL)
    try:
        await redis.flushdb()
    finally:
        await redis.aclose()
    refused = await post(gateway, key, chat_body(max_tokens=150))
    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "budget_exceeded"
    assert (await post(gateway, key, chat_body(max_tokens=50))).status_code == 200


async def test_settle_never_leaves_the_budget_counter_below_zero(infra, clean_stores):
    redis = Redis.from_url(TEST_REDIS_URL)
    try:
        settle = redis.register_script(SETTLE_LUA)
        await redis.set("budget:k:day", 10, ex=1000)
        await settle(keys=["rl:tok:k", "budget:k:day"], args=[-100, 1000])
        assert int(await redis.get("budget:k:day")) == 0
        assert 0 < await redis.ttl("budget:k:day") <= 1000
    finally:
        await redis.aclose()


async def test_request_that_reached_no_provider_gives_back_its_request_allowance(
    gateway, monkeypatch
):
    created = await create_key(gateway, rpm_limit=2, user_rpm_limit=2)
    key = created["key"]
    body = chat_body(user="visitor")
    with monkeypatch.context() as patch:
        patch.setattr(ProviderStatus, "begin", lambda self, name: None)
        for _ in range(2):
            r = await post(gateway, key, body)
            assert r.status_code == 503
            assert r.json()["error"]["code"] == "no_provider_available"
    for _ in range(2):
        assert (await post(gateway, key, body)).status_code == 200
    assert (await post(gateway, key, body)).status_code == 429
    statuses = [row["status"] for row in await usage_rows(4)]
    assert statuses.count("no_provider_available") == 2


async def test_client_leaving_while_the_limiter_admits_is_refunded_and_recorded(
    gateway, monkeypatch
):
    key = (await create_key(gateway, rpm_limit=1, tpm_limit=1000))["key"]
    admit, close = Limiter.admit, Call.close
    released, disconnected = threading.Event(), threading.Event()

    async def slow_admit(self, *args):
        admission = await admit(self, *args)
        while not released.is_set():
            await asyncio.sleep(0.01)
        return admission

    async def noticing_close(self):
        disconnected.set()
        await close(self)

    monkeypatch.setattr(Limiter, "admit", slow_admit)
    monkeypatch.setattr(Call, "close", noticing_close)
    try:
        async with httpx.AsyncClient(timeout=0.3) as client:
            with pytest.raises(httpx.ReadTimeout):
                await client.post(
                    f"{gateway.url}/v1/chat/completions",
                    json=chat_body(max_tokens=900),
                    headers={"Authorization": f"Bearer {key}"},
                )
        while not disconnected.is_set():
            await asyncio.sleep(0.01)
    finally:
        released.set()
    (row,) = await usage_rows(1)
    assert row["status"] == "client_cancelled"
    assert row["provider"] is None
    monkeypatch.undo()
    r = await post(gateway, key, chat_body(max_tokens=900))
    assert r.status_code == 200


async def test_usage_backlog_full_gives_503(make_gateway, mock):
    gw = make_gateway(mock.url, usage_buffer_max=2)
    key = (await create_key(gw))["key"]
    assert (await post(gw, key)).status_code == 200
    await usage_rows(1)
    conn = await asyncpg.connect(TEST_DB_URL)
    tx = conn.transaction()
    await tx.start()
    try:
        await conn.execute("lock table usage_records in access exclusive mode")
        answers = [await post(gw, key) for _ in range(6)]
    finally:
        await tx.rollback()
        await conn.close()
    codes = [r.status_code for r in answers]
    assert codes[0] == 200 and 503 in codes
    full = answers[codes.index(503)]
    assert full.json()["error"]["code"] == "usage_backlog_full"
    assert len(await usage_rows(1 + codes.count(200))) == 1 + codes.count(200)


async def test_requests_in_flight_when_the_backlog_fills_still_get_rows(make_gateway, mock):
    gw = make_gateway(mock.url, usage_buffer_max=3)
    key = (await create_key(gw))["key"]
    assert (await post(gw, key)).status_code == 200
    await usage_rows(1)
    mock.set_behaviour(latency_ms=500)
    conn = await asyncpg.connect(TEST_DB_URL)
    tx = conn.transaction()
    await tx.start()
    try:
        await conn.execute("lock table usage_records in access exclusive mode")
        answers = await asyncio.gather(*(post(gw, key) for _ in range(10)))
    finally:
        await tx.rollback()
        await conn.close()
    codes = Counter(r.status_code for r in answers)
    assert codes[503] > 0 and codes[200] > 0, codes
    expected = 1 + codes[200]
    assert len(await usage_rows(expected)) == expected, codes


async def used_today(gw) -> int:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(f"{gw.url}/admin/keys", headers={"X-Admin-Key": ADMIN_KEY})
    return r.json()[0]["tokens_used_today"]


@pytest.mark.parametrize(
    "fields",
    [
        {"max_tokens": -1_000_000},
        {"max_tokens": 0},
        {"max_completion_tokens": -5},
        {"n": 0},
        {"n": 100},
        {"max_tokens": 10_000_000},
    ],
)
async def test_bad_cost_fields_get_400_and_leave_the_budget_alone(gateway, fields):
    key = (await create_key(gateway))["key"]
    assert (await post(gateway, key, chat_body(max_tokens=10))).status_code == 200
    before = await used_today(gateway)
    r = await post(gateway, key, chat_body(**fields))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request"
    assert await used_today(gateway) == before


async def test_n_multiplies_the_reserved_tokens(gateway):
    key = (await create_key(gateway, tpm_limit=1000))["key"]
    r = await post(gateway, key, chat_body(max_tokens=300, n=4))
    assert r.status_code == 400
