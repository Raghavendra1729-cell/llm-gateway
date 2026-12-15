import logging
import math
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.clients.db import DB_ERRORS
from app.clients.redis import DOWN, RedisGuard
from app.errors import GatewayError
from app.repositories import usage as usage_repo
from app.repositories.keys import ApiKey

log = logging.getLogger(__name__)

HERE = Path(__file__).parent
BUCKET_LUA = (HERE / "bucket.lua").read_text()
ADMIT_LUA = BUCKET_LUA + (HERE / "admit.lua").read_text()
ATTEMPTS_LUA = BUCKET_LUA + (HERE / "attempts.lua").read_text()
SETTLE_LUA = (HERE / "settle.lua").read_text()

ALLOWED, SEED_NEEDED, REQUESTS, TOKENS, USER, BUDGET = range(6)
MESSAGES = {
    REQUESTS: ("rate_limit_exceeded", "request rate limit reached for this key"),
    TOKENS: ("rate_limit_exceeded", "token rate limit reached for this key"),
    USER: ("user_rate_limit_exceeded", "request rate limit reached for this user"),
    BUDGET: ("budget_exceeded", "daily token budget used up for this key"),
}
BUDGET_TTL_S = 172800


class TokenBucket:
    def __init__(
        self, capacity: float, per_second: float, clock: Callable[[], float] = time.monotonic
    ):
        self.capacity = capacity
        self.per_second = per_second
        self.clock = clock
        self.tokens = capacity
        self.updated = clock()

    def wait(self, amount: float = 1) -> float:
        """0 when `amount` is there, else the seconds until it is. Takes nothing."""
        now = self.clock()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.per_second)
        self.updated = now
        return 0.0 if self.tokens >= amount else (amount - self.tokens) / self.per_second

    def take(self, amount: float = 1) -> float:
        """0 when `amount` was taken, else the seconds to wait."""
        missing = self.wait(amount)
        if not missing:
            self.tokens -= amount
        return missing


def retry_after(seconds: float) -> str:
    return str(max(1, math.ceil(seconds)))


class BucketMap:
    """Token buckets by name, least recently used first; bounded so ids cannot grow it forever."""

    def __init__(
        self,
        max_size: int = 10_000,
        idle_s: float = 60,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.max_size = max_size
        self.idle_s = idle_s
        self.clock = clock
        self.buckets: OrderedDict[str, TokenBucket] = OrderedDict()

    def get(self, name: str, capacity: float, per_second: float) -> TokenBucket:
        bucket = self.buckets.get(name)
        if bucket is None:
            self._make_room()
            bucket = self.buckets[name] = TokenBucket(capacity, per_second, self.clock)
        bucket.capacity, bucket.per_second = capacity, per_second
        self.buckets.move_to_end(name)
        return bucket

    def _make_room(self) -> None:
        now = self.clock()
        # A bucket idle for a minute is full again, so dropping it changes nothing.
        while self.buckets:
            oldest = next(iter(self.buckets.values()))
            if now - oldest.updated <= self.idle_s:
                break
            self.buckets.popitem(last=False)
        while len(self.buckets) >= self.max_size:
            self.buckets.popitem(last=False)


def user_hash(user: str) -> str:
    return sha256(user.encode()).hexdigest()[:16]


def redis_keys(key: ApiKey, user: str | None, day: datetime) -> list[str]:
    """Request bucket, token bucket, budget counter, user bucket ("-" when there is no user)."""
    user_key = f"rl:user:{key.id}:{user_hash(user)}" if user else "-"
    return [f"rl:req:{key.id}", f"rl:tok:{key.id}", f"budget:{key.id}:{day:%Y%m%d}", user_key]


@dataclass
class Admission:
    estimate: int
    key: ApiKey
    user: str | None = None
    day: datetime | None = None
    remaining_requests: int | None = None
    remaining_tokens: int | None = None
    settle_in_redis: bool = True


class Limiter:
    def __init__(
        self,
        redis: Redis,
        pool,
        guard: RedisGuard,
        fallback_rpm: int,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self.redis = redis
        self.pool = pool
        self.guard = guard
        self.fallback_rpm = fallback_rpm
        self.now = now
        self.key_buckets = BucketMap()
        self.user_buckets = BucketMap()
        self.token_buckets = BucketMap()
        self.attempt_buckets = BucketMap(idle_s=3600)
        self.admit_script = redis.register_script(ADMIT_LUA)
        self.attempts_script = redis.register_script(ATTEMPTS_LUA)
        self.settle_script = redis.register_script(SETTLE_LUA)

    async def admit(self, key: ApiKey, user: str | None, estimate: int) -> Admission:
        if estimate < 1:
            raise GatewayError(400, "invalid_request", "token estimate must be positive")
        if estimate > key.tpm_limit:
            raise GatewayError(
                400,
                "invalid_request",
                f"prompt plus max_tokens ({estimate}) is more than this key's tokens per minute"
                f" limit ({key.tpm_limit})",
            )
        if estimate > key.daily_tokens:
            raise GatewayError(
                400,
                "invalid_request",
                f"prompt plus max_tokens ({estimate}) is more than this key's daily budget"
                f" ({key.daily_tokens})",
            )
        if self.guard.skip():
            return self._without_redis(key, user, estimate, self.guard.reason)
        try:
            return await self._admit_redis(key, user, estimate)
        except RedisError as exc:
            return self._without_redis(key, user, estimate, self.guard.failure(exc))

    def _without_redis(self, key: ApiKey, user: str | None, estimate: int, reason) -> Admission:
        if reason != DOWN:
            # Redis may still run what we sent it, so admitting here could double the allowance.
            raise GatewayError(
                503,
                "limiter_unavailable",
                "rate limiter is not answering, try again shortly",
                {"Retry-After": str(self.guard.retry_in())},
            )
        return self._admit_fallback(key, user, estimate)

    async def _admit_redis(self, key: ApiKey, user: str | None, estimate: int) -> Admission:
        user_limit = (key.user_rpm_limit if user else None) or 0
        day = self.today()
        keys = redis_keys(key, user, day)
        args = [key.rpm_limit, key.tpm_limit, key.daily_tokens, estimate, user_limit]
        code, first, second = await self.admit_script(keys=keys, args=args)
        self.guard.success()
        if code == SEED_NEEDED:
            await self._seed(key.id, keys[2], day)
            code, first, second = await self.admit_script(keys=keys, args=args)
        if code == SEED_NEEDED:
            raise GatewayError(503, "budget_unavailable", "could not read the daily budget")
        if code == ALLOWED:
            return Admission(estimate, key, user, day, first, second)
        error, message = MESSAGES[code]
        raise GatewayError(429, error, message, {"Retry-After": str(first)})

    def today(self) -> datetime:
        """Start of the budget day in UTC, from this process's clock."""
        now = self.now()
        return datetime(now.year, now.month, now.day, tzinfo=UTC)

    async def _seed(self, key_id: str, budget_key: str, day: datetime) -> None:
        # A Postgres failure here is not a Redis outage and must not skip the budget.
        try:
            used = await usage_repo.tokens_on(self.pool, key_id, day)
        except DB_ERRORS as exc:
            log.error("could not seed the daily budget", extra={"reason": type(exc).__name__})
            raise GatewayError(
                503, "budget_unavailable", "could not read the daily budget"
            ) from exc
        await self.redis.set(budget_key, used, nx=True, ex=BUDGET_TTL_S)

    def _admit_fallback(self, key: ApiKey, user: str | None, estimate: int) -> Admission:
        """In-process buckets, request rates capped at fallback_rpm. No daily budget."""
        rpm = min(key.rpm_limit, self.fallback_rpm)
        requests = self.key_buckets.get(key.id, rpm, rpm / 60)
        checks = [(requests, 1, REQUESTS)]
        if user and key.user_rpm_limit:
            user_rpm = min(key.user_rpm_limit, self.fallback_rpm)
            name = f"{key.id}:{user_hash(user)}"
            checks.append((self.user_buckets.get(name, user_rpm, user_rpm / 60), 1, USER))
        tokens = self.token_buckets.get(key.id, key.tpm_limit, key.tpm_limit / 60)
        checks.append((tokens, estimate, TOKENS))
        taken = []
        for bucket, amount, code in checks:
            wait = bucket.take(amount)
            if wait:
                for earlier, given in taken:  # a refused request must not use up any allowance
                    earlier.tokens += given
                raise GatewayError(429, *MESSAGES[code], {"Retry-After": retry_after(wait)})
            taken.append((bucket, amount))
        return Admission(
            estimate, key, remaining_requests=int(requests.tokens), settle_in_redis=False
        )

    async def attempt(self, name: str, capacity: int, per_minute: float, cost: int) -> int:
        """Seconds until `name` may try again, 0 when it may; an allowed attempt is charged `cost`.

        Without Redis this uses an in-process bucket whatever the failure was: a few extra
        attempts are harmless here, while refusing every attempt would lock the admin out.
        """
        if not self.guard.skip():
            try:
                left = await self.attempts_script(keys=[name], args=[capacity, per_minute, cost])
            except RedisError as exc:
                self.guard.failure(exc)
            else:
                self.guard.success()
                return int(left)
        bucket = self.attempt_buckets.get(name, capacity, per_minute / 60)
        missing = bucket.take(cost) if cost else bucket.wait(1)
        return math.ceil(missing)

    async def settle(
        self, admission: Admission, actual: int, refund_requests: bool = False
    ) -> int | None:
        if not admission.settle_in_redis or self.guard.is_open():
            return None
        key, user = admission.key, admission.user
        requests, tokens, budget, user_bucket = redis_keys(key, user, admission.day)
        try:
            left = await self.settle_script(
                keys=[tokens, budget, requests, user_bucket],
                args=[
                    actual - admission.estimate,
                    key.tpm_limit,
                    int(refund_requests),
                    key.rpm_limit,
                    (key.user_rpm_limit if user else None) or 0,
                ],
            )
        except RedisError as exc:
            log.warning("could not settle token usage")
            self.guard.failure(exc)
            return None
        self.guard.success()
        return left

    async def used_today(self, key_ids: list[str]) -> dict[str, int]:
        if not key_ids:
            return {}
        counters = await self.redis_counters(key_ids)
        missing = [k for k in key_ids if k not in counters]
        if missing:
            counters |= await usage_repo.tokens_on_many(self.pool, missing, self.today())
        return {k: counters.get(k, 0) for k in key_ids}

    async def redis_counters(self, key_ids: list[str]) -> dict[str, int]:
        if self.guard.skip():
            return {}
        day = f"{self.today():%Y%m%d}"
        try:
            values = await self.redis.mget([f"budget:{k}:{day}" for k in key_ids])
        except RedisError as exc:
            self.guard.failure(exc)
            return {}
        self.guard.success()
        return {k: int(v) for k, v in zip(key_ids, values, strict=True) if v is not None}
