from types import SimpleNamespace

import pytest

from app.clients.redis import RedisGuard
from app.errors import GatewayError
from app.services import auth


def test_new_key_format_hash_and_prefix():
    key, key_hash, prefix = auth.new_key()
    assert key.startswith("gw_") and len(key) > 30
    assert key_hash == auth.hash_key(key) and len(key_hash) == 64
    assert prefix == key[:10]
    assert auth.new_key()[0] != key


def test_bearer_token_parsing():
    assert auth.bearer_token("Bearer abc") == "abc"
    assert auth.bearer_token("bearer abc") == "abc"
    assert auth.bearer_token("Basic abc") is None
    assert auth.bearer_token("Bearer ") is None
    assert auth.bearer_token(None) is None


class EmptyRedis:
    async def get(self, name):
        return None


class DownPostgres:
    async def fetchrow(self, *args):
        raise ConnectionRefusedError(61, "postgres is down")


async def test_postgres_down_with_an_uncached_key_is_503_auth_unavailable():
    state = SimpleNamespace(
        redis=EmptyRedis(), guard=RedisGuard(5), db=DownPostgres(), key_cache_secret=b"test"
    )
    key, _, _ = auth.new_key()
    with pytest.raises(GatewayError) as err:
        await auth.authenticate(state, f"Bearer {key}")
    assert err.value.status == 503 and err.value.code == "auth_unavailable"
    assert err.value.headers["Retry-After"]


class FakeRedis:
    def __init__(self):
        self.values = {}
        self.calls = 0

    async def get(self, name):
        self.calls += 1
        return self.values.get(name)

    async def set(self, name, value, ex=None, nx=False):
        self.calls += 1
        if not (nx and name in self.values):
            self.values[name] = value
            self.ttl = ex


class NoSuchKey:
    reads = 0

    async def fetchrow(self, *args):
        self.reads += 1
        return None


def state_without_keys() -> SimpleNamespace:
    return SimpleNamespace(
        redis=FakeRedis(), guard=RedisGuard(5), db=NoSuchKey(), key_cache_secret=b"test"
    )


@pytest.mark.parametrize(
    "token", ["nope", "gw_short", "sk-" + "a" * 32, "gw_" + "a" * 33, "gw_" + "a" * 31 + "!"]
)
async def test_token_that_was_never_issued_in_this_shape_is_401_without_any_lookup(token):
    state = state_without_keys()
    with pytest.raises(GatewayError) as err:
        await auth.authenticate(state, f"Bearer {token}")
    assert err.value.status == 401 and err.value.code == "invalid_api_key"
    assert state.redis.calls == 0 and state.db.reads == 0


async def test_unknown_key_is_read_from_postgres_once_then_answered_from_redis():
    state = state_without_keys()
    key, _, _ = auth.new_key()
    for _ in range(3):
        with pytest.raises(GatewayError) as err:
            await auth.authenticate(state, f"Bearer {key}")
        assert err.value.status == 401
    assert state.db.reads == 1
    assert state.redis.ttl == auth.UNKNOWN_TTL_S
