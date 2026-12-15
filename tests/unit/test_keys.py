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
