import json
from dataclasses import asdict

import asyncpg
import httpx
import pytest
from redis.asyncio import Redis

from app.repositories import keys
from app.services import auth
from tests.conftest import (
    ADMIN_KEY,
    HTTP_TIMEOUT,
    TEST_DB_URL,
    TEST_REDIS_URL,
    create_key,
    post,
)

pytestmark = pytest.mark.integration
ADMIN = {"X-Admin-Key": ADMIN_KEY}


async def test_create_returns_full_key_once_and_list_hides_it(gateway):
    created = await create_key(gateway, name="diablo", user_rpm_limit=7)
    assert created["key"].startswith("gw_") and created["key_prefix"] == created["key"][:10]
    assert created["user_rpm_limit"] == 7
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        listed = (await client.get(f"{gateway.url}/admin/keys", headers=ADMIN)).json()
    assert [k["name"] for k in listed] == ["diablo"]
    assert "key" not in listed[0] and listed[0]["tokens_used_today"] == 0


async def test_list_shows_tokens_used_today(gateway):
    created = await create_key(gateway)
    await post(gateway, created["key"])
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        listed = (await client.get(f"{gateway.url}/admin/keys", headers=ADMIN)).json()
    assert 0 < listed[0]["tokens_used_today"] < 1000


async def test_admin_needs_the_admin_key(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        none = await client.get(f"{gateway.url}/admin/keys")
        wrong = await client.get(f"{gateway.url}/admin/keys", headers={"X-Admin-Key": "x"})
    assert none.status_code == 401 and wrong.status_code == 401


async def test_revoked_key_fails_immediately_despite_cache(gateway):
    created = await create_key(gateway)
    assert (await post(gateway, created["key"])).status_code == 200
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.patch(
            f"{gateway.url}/admin/keys/{created['id']}", json={"active": False}, headers=ADMIN
        )
    assert r.status_code == 200 and r.json()["active"] is False
    assert (await post(gateway, created["key"])).status_code == 401


async def test_patch_limits_apply_at_once(gateway):
    created = await create_key(gateway, rpm_limit=1000)
    assert (await post(gateway, created["key"])).status_code == 200
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.patch(
            f"{gateway.url}/admin/keys/{created['id']}", json={"tpm_limit": 5}, headers=ADMIN
        )
    assert r.json()["tpm_limit"] == 5
    assert (await post(gateway, created["key"])).status_code == 400


async def test_patch_can_clear_user_limit_and_reactivate(gateway):
    created = await create_key(gateway, user_rpm_limit=3)
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        url = f"{gateway.url}/admin/keys/{created['id']}"
        cleared = await client.patch(url, json={"user_rpm_limit": None}, headers=ADMIN)
        await client.patch(url, json={"active": False}, headers=ADMIN)
        back = await client.patch(url, json={"active": True}, headers=ADMIN)
    assert cleared.json()["user_rpm_limit"] is None
    assert back.json()["active"] is True
    assert (await post(gateway, created["key"])).status_code == 200


async def test_unknown_key_id_is_404(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.patch(
            f"{gateway.url}/admin/keys/00000000-0000-0000-0000-000000000000",
            json={"active": False},
            headers=ADMIN,
        )
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


async def test_bearer_header_required_shape(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(f"{gateway.url}/v1/models", headers={"Authorization": "Basic abc"})
    assert r.status_code == 401


async def test_revoke_between_read_and_cache_fill_still_wins(make_gateway, mock):
    secret = "test-secret"
    gw = make_gateway(mock.url, key_cache_secret=secret)
    created = await create_key(gw)
    key_hash = auth.hash_key(created["key"])
    pool = await asyncpg.connect(TEST_DB_URL)
    redis = Redis.from_url(TEST_REDIS_URL, decode_responses=True)
    try:
        stale = await keys.get_by_hash(pool, key_hash)
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            r = await client.patch(
                f"{gw.url}/admin/keys/{created['id']}", json={"active": False}, headers=ADMIN
            )
        assert r.status_code == 200
        await auth.remember(redis, key_hash, stale, 60, secret.encode())
    finally:
        await pool.close()
        await redis.aclose()
    assert stale.active is True
    assert (await post(gw, created["key"])).status_code == 401


async def test_key_id_that_is_not_a_uuid_is_400(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        patched = await client.patch(
            f"{gateway.url}/admin/keys/not-a-uuid", json={"active": False}, headers=ADMIN
        )
    assert patched.status_code == 400


@pytest.mark.parametrize("limit", ["rpm_limit", "tpm_limit", "daily_tokens", "active"])
async def test_patch_cannot_set_required_fields_to_null(gateway, limit):
    created = await create_key(gateway)
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.patch(
            f"{gateway.url}/admin/keys/{created['id']}", json={limit: None}, headers=ADMIN
        )
    assert r.status_code == 400


@pytest.mark.parametrize("limit", ["rpm_limit", "tpm_limit", "daily_tokens", "user_rpm_limit"])
async def test_limits_must_be_at_least_one(gateway, limit):
    created = await create_key(gateway)
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        patched = await client.patch(
            f"{gateway.url}/admin/keys/{created['id']}", json={limit: 0}, headers=ADMIN
        )
        body = {"name": "x", "rpm_limit": 1, "tpm_limit": 1, "daily_tokens": 1} | {limit: 0}
        made = await client.post(f"{gateway.url}/admin/keys", json=body, headers=ADMIN)
    assert patched.status_code == 400 and made.status_code == 400


async def test_patch_with_nothing_to_change_returns_the_key(gateway):
    created = await create_key(gateway)
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.patch(
            f"{gateway.url}/admin/keys/{created['id']}", json={"name": "ignored"}, headers=ADMIN
        )
    assert r.status_code == 200 and r.json()["name"] == created["name"]


async def test_revoke_is_503_when_the_revoked_marker_cannot_be_written(make_gateway, mock):
    gw = make_gateway(mock.url, redis_url="redis://127.0.0.1:1/0")
    created = await create_key(gw)
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.patch(
            f"{gw.url}/admin/keys/{created['id']}", json={"active": False}, headers=ADMIN
        )
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "cache_unavailable"
    conn = await asyncpg.connect(TEST_DB_URL)
    try:
        active = await conn.fetchval("select active from api_keys where id = $1", created["id"])
    finally:
        await conn.close()
    assert active is False


@pytest.mark.parametrize("change", [{"rpm_limit": 1}, {"active": True}])
async def test_change_to_an_active_key_is_503_when_the_cached_copy_cannot_be_dropped(
    make_gateway, mock, change
):
    gw = make_gateway(mock.url, redis_url="redis://127.0.0.1:1/0")
    created = await create_key(gw)
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.patch(f"{gw.url}/admin/keys/{created['id']}", json=change, headers=ADMIN)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "cache_unavailable"


async def test_limits_above_the_int4_column_are_400_not_500(gateway):
    created = await create_key(gateway)
    too_big = 2**31
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for field in ("rpm_limit", "tpm_limit", "daily_tokens", "user_rpm_limit"):
            body = {"name": "x", "rpm_limit": 1, "tpm_limit": 1, "daily_tokens": 1} | {
                field: too_big
            }
            r = await client.post(f"{gateway.url}/admin/keys", json=body, headers=ADMIN)
            assert r.status_code == 400, (field, r.text)
            r = await client.patch(
                f"{gateway.url}/admin/keys/{created['id']}", json={field: too_big}, headers=ADMIN
            )
            assert r.status_code == 400, (field, r.text)


async def test_record_planted_in_redis_for_a_token_never_issued_is_401(gateway):
    created = await create_key(gateway)
    forged = "gw_" + "f" * 32
    forged_hash = auth.hash_key(forged)
    pool = await asyncpg.connect(TEST_DB_URL)
    redis = Redis.from_url(TEST_REDIS_URL, decode_responses=True)
    try:
        record = await keys.get_by_hash(pool, auth.hash_key(created["key"]))
        payload = json.dumps(asdict(record))
        await redis.set(f"key:{forged_hash}", payload, ex=60)
    finally:
        await pool.close()
        await redis.aclose()
    assert (await post(gateway, forged)).status_code == 401
