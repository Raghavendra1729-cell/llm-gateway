import httpx
import pytest

from app.api.deps import FAILED_ADMIN_LOGINS, MIN_ADMIN_KEY_LENGTH
from tests.conftest import ADMIN_KEY, HTTP_TIMEOUT

pytestmark = pytest.mark.integration
ADMIN = {"X-Admin-Key": ADMIN_KEY}
WRONG = {"X-Admin-Key": "w" * MIN_ADMIN_KEY_LENGTH}


async def fail(client: httpx.AsyncClient, url: str, times: int, **headers) -> list[int]:
    codes = []
    for _ in range(times):
        r = await client.get(f"{url}/admin/keys", headers=WRONG | headers)
        codes.append(r.status_code)
    return codes


async def test_failed_logins_are_limited_per_address(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        assert await fail(client, gateway.url, FAILED_ADMIN_LOGINS) == [401] * FAILED_ADMIN_LOGINS
        blocked = await client.get(f"{gateway.url}/admin/keys", headers=WRONG)
        right = await client.get(f"{gateway.url}/admin/keys", headers=ADMIN)
    assert blocked.status_code == 429 and right.status_code == 429
    body = right.json()["error"]
    assert body["code"] == "admin_login_limited"
    wait = int(right.headers["Retry-After"])
    assert 1 <= wait <= 60 and f"try again in {wait} s" in body["message"]


async def test_the_right_key_does_not_use_up_attempts(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for _ in range(FAILED_ADMIN_LOGINS + 5):
            assert (await client.get(f"{gateway.url}/admin/keys", headers=ADMIN)).status_code == 200
        assert await fail(client, gateway.url, 1) == [401]


async def test_forwarded_for_is_ignored_unless_trusted(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for n in range(FAILED_ADMIN_LOGINS):
            await fail(client, gateway.url, 1, **{"X-Forwarded-For": f"10.0.0.{n}"})
        r = await client.get(
            f"{gateway.url}/admin/keys", headers=ADMIN | {"X-Forwarded-For": "10.9.9.9"}
        )
    assert r.status_code == 429


async def test_trusted_proxy_limits_each_client_by_the_last_forwarded_address(make_gateway, mock):
    gw = make_gateway(mock.url, trust_x_forwarded_for=True)
    attacker = {"X-Forwarded-For": "6.6.6.6, 10.0.0.1"}
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        await fail(client, gw.url, FAILED_ADMIN_LOGINS, **attacker)
        again = await client.get(f"{gw.url}/admin/keys", headers=ADMIN | attacker)
        spoofed = await client.get(
            f"{gw.url}/admin/keys", headers=ADMIN | {"X-Forwarded-For": "1.1.1.1, 10.0.0.1"}
        )
        owner = await client.get(
            f"{gw.url}/admin/keys", headers=ADMIN | {"X-Forwarded-For": "10.0.0.2"}
        )
    assert again.status_code == 429 and spoofed.status_code == 429
    assert owner.status_code == 200


@pytest.mark.parametrize("admin_key", ["", "x" * (MIN_ADMIN_KEY_LENGTH - 1)])
async def test_admin_is_off_without_a_long_enough_key(make_gateway, mock, admin_key):
    gw = make_gateway(mock.url, admin_key=admin_key)
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        sent = await client.get(f"{gw.url}/admin/keys", headers={"X-Admin-Key": admin_key})
        none = await client.get(f"{gw.url}/admin/keys")
    assert sent.status_code == 503 and none.status_code == 503
    assert sent.json()["error"]["code"] == "admin_disabled"


async def test_key_in_the_query_string_is_not_accepted(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(f"{gateway.url}/admin/keys", params={"x_admin_key": ADMIN_KEY})
        r2 = await client.get(f"{gateway.url}/admin/keys", params={"admin_key": ADMIN_KEY})
    assert r.status_code == 401 and r2.status_code == 401


async def test_admin_answers_carry_no_store_and_no_cors(gateway):
    origin = {"Origin": "https://evil.example"}
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(f"{gateway.url}/admin/keys", headers=ADMIN | origin)
        asks = {
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-admin-key",
        }
        preflight = await client.options(f"{gateway.url}/admin/keys", headers=origin | asks)
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "access-control-allow-origin" not in r.headers
    assert "access-control-allow-origin" not in preflight.headers
