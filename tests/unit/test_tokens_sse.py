import json
import math
from datetime import UTC, datetime

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.clients.redis import RedisGuard
from app.errors import GatewayError
from app.repositories.keys import ApiKey
from app.services import sse, tokens
from app.services.limiter import SEED_NEEDED, BucketMap, Limiter, TokenBucket, retry_after


async def lines(items):
    for item in items:
        yield item


async def collect(items):
    return [event async for event in sse.data_events(lines(items))]


def test_estimate_chars_over_four_plus_max_tokens():
    assert tokens.estimate_request(11, 10, 1) == math.ceil(11 / 4) + 10
    assert tokens.estimate_request(11, 10, 3) == math.ceil(11 / 4) + 30


def test_completion_cap_takes_the_larger_limit_or_the_default():
    assert tokens.completion_cap(None, None, 512) == 512
    assert tokens.completion_cap(10, None, 512) == 10
    assert tokens.completion_cap(10, 900, 512) == 900


def test_body_chars_count_every_field_not_only_the_messages():
    plain = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
    with_tools = plain | {"tools": [{"type": "function", "function": {"name": "f" * 400}}]}
    assert tokens.body_chars(with_tools) >= tokens.body_chars(plain) + 400


async def test_sse_events_join_data_and_skip_comments():
    got = await collect(['data: {"a": 1}', "", ": ping", "data: [DONE]", ""])
    assert got == ['{"a": 1}', "[DONE]"]


async def test_sse_keeps_unterminated_last_event():
    assert await collect(["data: x"]) == ["x"]


def test_read_chunk_content_and_usage():
    chunk = '{"choices": [{"delta": {"content": "hello"}}]}'
    assert sse.read_chunk(chunk) == (5, None, None)
    final = '{"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 4}}'
    assert sse.read_chunk(final) == (0, (3, 4), None)


@pytest.mark.parametrize(
    ("delta", "chars"),
    [
        ({"tool_calls": [{"index": 0, "function": {"name": "f", "arguments": '{"a":'}}]}, 6),
        ({"reasoning_content": "thinking"}, 8),
        ({"content": "hi", "reasoning_content": "hm"}, 4),
    ],
)
def test_read_chunk_counts_tool_calls_and_reasoning_as_output(delta, chars):
    assert sse.read_chunk(json.dumps({"choices": [{"delta": delta}]})) == (chars, None, None)


def test_read_chunk_role_only_chunk_has_no_output():
    chunk = json.dumps({"choices": [{"delta": {"role": "assistant", "content": ""}}]})
    assert sse.read_chunk(chunk) == (0, None, None)


def test_read_chunk_ignores_garbage():
    assert sse.read_chunk("[DONE]") == (0, None, None)
    assert sse.read_chunk("[1, 2]") == (0, None, None)
    assert sse.read_chunk('{"usage": {"prompt_tokens": "x"}}') == (0, None, None)


@pytest.mark.parametrize(
    "choices", [[None], [3, "x"], [{"delta": None}], [{"delta": "x"}], {"delta": {}}, 7]
)
def test_read_chunk_survives_choices_that_are_not_what_they_should_be(choices):
    assert sse.read_chunk(json.dumps({"choices": choices})) == (0, None, None)


def test_answer_without_usage_is_charged_for_tool_calls_and_reasoning():
    call = {"id": "c1", "type": "function", "function": {"name": "f", "arguments": '{"a":1}'}}
    message = {"content": None, "reasoning_content": "hmm", "tool_calls": [call]}
    payload = {"choices": [{"message": message}, None, {"message": {"content": "hello"}}]}
    assert tokens.output_chars(payload, "message") == len("hmm" + "c1function" + 'f{"a":1}hello')


def test_bucket_allows_capacity_then_waits():
    now = [0.0]
    bucket = TokenBucket(2, 1 / 30, clock=lambda: now[0])
    assert bucket.take() == 0 and bucket.take() == 0
    assert bucket.take() == 30
    now[0] = 30
    assert bucket.take() == 0


def test_retry_after_rounds_up_and_is_at_least_one():
    assert retry_after(0.2) == "1"
    assert retry_after(2.1) == "3"


class FakeRedis:
    """Stands in for Redis; `script` is what the admission script returns or raises."""

    def __init__(self, script):
        self.script = script

    def register_script(self, lua):
        return self.script

    async def mget(self, keys):
        raise AssertionError("redis must not be called")


class BrokenPool:
    async def fetchval(self, *args):
        raise OSError("postgres is down")


def a_key(rpm: int = 10) -> ApiKey:
    return ApiKey("k", "t", "gw_", rpm, 100, 100, None, True)


async def test_limiter_refuses_a_non_positive_estimate():
    limiter = Limiter(FakeRedis(None), pool=None, guard=RedisGuard(5), fallback_rpm=10)
    for estimate in (0, -50):
        with pytest.raises(GatewayError) as err:
            await limiter.admit(a_key(), None, estimate)
        assert err.value.status == 400


async def test_postgres_failure_while_seeding_is_503_not_a_redis_fallback():
    async def script(keys, args):
        return [SEED_NEEDED, 0, 0]

    limiter = Limiter(FakeRedis(script), pool=BrokenPool(), guard=RedisGuard(5), fallback_rpm=10)
    with pytest.raises(GatewayError) as err:
        await limiter.admit(a_key(), None, 5)
    assert err.value.status == 503 and err.value.code == "budget_unavailable"


def refused() -> RedisConnectionError:
    try:
        raise RedisConnectionError("refused") from ConnectionRefusedError(61, "refused")
    except RedisConnectionError as exc:
        return exc


async def test_redis_down_uses_the_key_rpm_in_process():
    async def script(keys, args):
        raise refused()

    limiter = Limiter(FakeRedis(script), pool=None, guard=RedisGuard(5), fallback_rpm=10)
    key = a_key(rpm=2)
    for _ in range(2):
        assert (await limiter.admit(key, None, 5)).settle_in_redis is False
    with pytest.raises(GatewayError) as err:
        await limiter.admit(key, None, 5)
    assert err.value.status == 429 and err.value.code == "rate_limit_exceeded"


async def test_redis_down_enforces_the_user_limit_without_using_up_the_key():
    async def script(keys, args):
        raise refused()

    limiter = Limiter(FakeRedis(script), pool=None, guard=RedisGuard(5), fallback_rpm=10)
    key = ApiKey("k", "t", "gw_", 3, 100, 100, 1, True)
    await limiter.admit(key, "a", 5)
    with pytest.raises(GatewayError) as err:
        await limiter.admit(key, "a", 5)
    assert err.value.code == "user_rate_limit_exceeded"
    assert int(err.value.headers["Retry-After"]) >= 1
    await limiter.admit(key, "b", 5)
    await limiter.admit(key, None, 5)  # the refused request did not use a key token


async def test_redis_down_holds_a_large_key_to_the_fallback_ceiling():
    async def script(keys, args):
        raise refused()

    limiter = Limiter(FakeRedis(script), pool=None, guard=RedisGuard(5), fallback_rpm=2)
    key = ApiKey("k", "t", "gw_", 1000, 1_000_000, 1_000_000, 1000, True)
    await limiter.admit(key, None, 5)
    await limiter.admit(key, "a", 5)
    with pytest.raises(GatewayError) as err:
        await limiter.admit(key, "b", 5)
    assert err.value.code == "rate_limit_exceeded"


async def test_redis_down_charges_the_estimate_to_an_in_process_token_bucket():
    async def script(keys, args):
        raise refused()

    limiter = Limiter(FakeRedis(script), pool=None, guard=RedisGuard(5), fallback_rpm=10)
    key = ApiKey("k", "t", "gw_", 10, 100, 1_000_000, None, True)
    await limiter.admit(key, None, 70)
    with pytest.raises(GatewayError) as err:
        await limiter.admit(key, None, 40)
    assert err.value.status == 429 and err.value.code == "rate_limit_exceeded"
    assert err.value.message.startswith("token")
    await limiter.admit(key, None, 30)  # the refused request gave back its request token too
    assert limiter.key_buckets.buckets["k"].tokens == pytest.approx(8, abs=0.01)


async def test_unsure_failure_is_503_and_the_guard_stays_open():
    calls = []

    async def script(keys, args):
        calls.append(1)
        raise RedisTimeoutError("slow")

    limiter = Limiter(FakeRedis(script), pool=None, guard=RedisGuard(5), fallback_rpm=10)
    for _ in range(3):
        with pytest.raises(GatewayError) as err:
            await limiter.admit(a_key(), None, 5)
        assert err.value.status == 503 and err.value.code == "limiter_unavailable"
        assert 1 <= int(err.value.headers["Retry-After"]) <= 5
    assert len(calls) == 1


def test_fallback_buckets_stay_bounded():
    now = [0.0]
    buckets = BucketMap(max_size=3, idle_s=60, clock=lambda: now[0])
    for name in "abc":
        buckets.get(name, 1, 1)
    buckets.get("a", 1, 1)  # a is now the most recently used
    buckets.get("d", 1, 1)  # none is idle, so the least recently used (b) goes
    assert list(buckets.buckets) == ["c", "a", "d"]
    now[0] = 100
    buckets.get("e", 1, 1)  # everything else is idle for more than 60 s
    assert list(buckets.buckets) == ["e"]


async def test_used_today_with_no_keys_does_not_call_redis():
    limiter = Limiter(FakeRedis(None), pool=None, guard=RedisGuard(5), fallback_rpm=10)
    assert await limiter.used_today([]) == {}


async def test_event_bytes_prefixes_every_line_and_round_trips():
    raw = sse.event_bytes("first\nsecond")
    assert raw == b"data: first\ndata: second\n\n"
    assert await collect(raw.decode().split("\n")) == ["first\nsecond"]


def test_usage_numbers_rejects_bools_negatives_and_non_numbers():
    assert tokens.usage_numbers({"prompt_tokens": 3, "completion_tokens": 0}) == (3, 0)
    assert tokens.usage_numbers({"prompt_tokens": True, "completion_tokens": 1}) is None
    assert tokens.usage_numbers({"prompt_tokens": 1, "completion_tokens": -1}) is None
    assert tokens.usage_numbers({"prompt_tokens": 1.5, "completion_tokens": 1}) is None
    assert tokens.usage_numbers(None) is None


class RecordingRedis:
    """Admission script that asks for a seed the first time it sees a budget key."""

    def __init__(self):
        self.budgets: dict[str, int] = {}

    def register_script(self, lua):
        async def script(keys, args):
            if keys[2] not in self.budgets:
                return [SEED_NEEDED, 0, 0]
            self.budgets[keys[2]] += args[3]
            return [0, 1, 1]

        return script

    async def set(self, name, value, nx=False, ex=None):
        self.budgets.setdefault(name, int(value))


class DayPool:
    def __init__(self):
        self.days = []

    async def fetchval(self, query, key_id, day_start):
        self.days.append(day_start)
        return 7


async def test_budget_day_rolls_over_at_utc_midnight_and_seeds_that_day():
    now = [datetime(2026, 12, 14, 23, 59, 59, tzinfo=UTC)]
    redis, pool = RecordingRedis(), DayPool()
    limiter = Limiter(redis, pool, guard=RedisGuard(5), fallback_rpm=10, now=lambda: now[0])
    await limiter.admit(a_key(), None, 5)
    now[0] = datetime(2026, 12, 15, 0, 0, 1, tzinfo=UTC)
    await limiter.admit(a_key(), None, 5)
    assert redis.budgets == {"budget:k:20261214": 12, "budget:k:20261215": 12}
    assert pool.days == [
        datetime(2026, 12, 14, tzinfo=UTC),
        datetime(2026, 12, 15, tzinfo=UTC),
    ]


async def test_redis_answering_clears_the_guard_even_if_seeding_from_postgres_fails():
    async def script(keys, args):
        return [SEED_NEEDED, 0, 0]

    guard = RedisGuard(5)
    guard.reason = "unsure"
    limiter = Limiter(FakeRedis(script), pool=BrokenPool(), guard=guard, fallback_rpm=10)
    with pytest.raises(GatewayError):
        await limiter.admit(a_key(), None, 5)
    assert guard.reason is None
