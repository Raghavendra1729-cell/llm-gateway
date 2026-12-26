import hashlib
import hmac
import json
import logging
import re
import secrets
from dataclasses import asdict

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.clients.db import DB_ERRORS
from app.clients.redis import RedisGuard
from app.errors import GatewayError
from app.repositories import keys
from app.repositories.keys import ApiKey

log = logging.getLogger(__name__)

REVOKED = "revoked"
UNKNOWN = "unknown"
UNKNOWN_TTL_S = 10
ISSUED_SHAPE = re.compile(r"gw_[A-Za-z0-9_-]{32}")


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def cache_name(secret: bytes, key_hash: str) -> str:
    return "key:" + hmac.new(secret, key_hash.encode(), hashlib.sha256).hexdigest()


def new_key() -> tuple[str, str, str]:
    key = "gw_" + secrets.token_urlsafe(24)
    return key, hash_key(key), key[:10]


def bearer_token(header: str | None) -> str | None:
    scheme, _, token = (header or "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


async def authenticate(state, authorization: str | None) -> ApiKey:
    token = bearer_token(authorization)
    if token is None:
        raise GatewayError(
            401, "invalid_api_key", "no API key: send the header Authorization: Bearer gw_..."
        )
    if not ISSUED_SHAPE.fullmatch(token):
        raise GatewayError(
            401,
            "invalid_api_key",
            "not a gateway key: they start with gw_ and are 35 characters long",
        )
    key_hash = hash_key(token)
    cached = await _cached(state.redis, state.guard, key_hash, state.key_cache_secret)
    if isinstance(cached, str):
        raise GatewayError(401, "invalid_api_key", "invalid API key")
    record = cached or await _from_postgres(state.db, key_hash)
    if record is None:
        await _remember_unknown(state.redis, state.guard, key_hash, state.key_cache_secret)
    if record is None or not record.active:
        raise GatewayError(401, "invalid_api_key", "invalid API key")
    if cached is None:
        await remember(
            state.redis,
            key_hash,
            record,
            state.settings.key_cache_ttl_s,
            state.key_cache_secret,
            state.guard,
        )
    return record


async def _from_postgres(pool, key_hash: str) -> ApiKey | None:
    try:
        return await keys.get_by_hash(pool, key_hash)
    except DB_ERRORS as exc:
        log.error("could not read the key from postgres", extra={"reason": type(exc).__name__})
        raise GatewayError(
            503, "auth_unavailable", "cannot check the API key right now", {"Retry-After": "5"}
        ) from exc


async def _cached(
    redis: Redis, guard: RedisGuard, key_hash: str, secret: bytes
) -> ApiKey | str | None:
    if guard.skip():
        return None
    try:
        raw = await redis.get(cache_name(secret, key_hash))
    except (RedisError, OSError) as exc:
        guard.failure(exc)
        return None
    guard.success()
    if raw is None or raw in (REVOKED, UNKNOWN):
        return raw
    return ApiKey(**json.loads(raw))


async def _remember_unknown(redis: Redis, guard: RedisGuard, key_hash: str, secret: bytes) -> None:
    """A repeated wrong key is answered from Redis for a few seconds instead of from Postgres.
    It cannot hide a new key: nobody can send a key before it has been created."""
    if guard.skip():
        return
    try:
        await redis.set(cache_name(secret, key_hash), UNKNOWN, ex=UNKNOWN_TTL_S, nx=True)
    except (RedisError, OSError) as exc:
        guard.failure(exc)
    else:
        guard.success()


async def remember(
    redis: Redis,
    key_hash: str,
    record: ApiKey,
    ttl: int,
    secret: bytes,
    guard: RedisGuard | None = None,
) -> None:
    if guard and guard.skip():
        return
    # NX: a revoke that landed after our Postgres read leaves a tombstone we must not overwrite.
    try:
        await redis.set(cache_name(secret, key_hash), json.dumps(asdict(record)), ex=ttl, nx=True)
    except (RedisError, OSError) as exc:
        log.warning("could not cache key record")
        if guard:
            guard.failure(exc)
    else:
        if guard:
            guard.success()


async def invalidate(redis: Redis, key_hash: str, active: bool, ttl: int, secret: bytes) -> None:
    name = cache_name(secret, key_hash)
    try:
        if active:
            await redis.delete(name)
        else:
            await redis.set(name, REVOKED, ex=ttl)
    except (RedisError, OSError) as exc:
        log.warning("could not update cached key record")
        # Postgres has the change, but the cached copy would keep the old one alive for `ttl`.
        raise GatewayError(
            503,
            "cache_unavailable",
            "the change is saved in the database but the cache could not be updated; retry",
            {"Retry-After": "5"},
        ) from exc
