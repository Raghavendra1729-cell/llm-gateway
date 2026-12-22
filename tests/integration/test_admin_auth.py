import asyncio
import json

import httpx
import pytest

from app.api import deps
from app.api.deps import FAILED_ADMIN_LOGINS, MIN_ADMIN_KEY_LENGTH
from tests.conftest import ADMIN_KEY, HTTP_TIMEOUT, create_key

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
        codes = await fail(client, gateway.url, FAILED_ADMIN_LOGINS)
        assert codes == [401] * FAILED_ADMIN_LOGINS, codes
        blocked = await client.get(f"{gateway.url}/admin/keys", headers=WRONG)
        none = await client.get(f"{gateway.url}/admin/keys")
    assert blocked.status_code == 429 and none.status_code == 429
    body = blocked.json()["error"]
    assert body["code"] == "admin_login_limited"
    wait = int(blocked.headers["Retry-After"])
    assert 1 <= wait <= 60 and f"try again in {wait} s" in body["message"]


async def test_parallel_wrong_keys_are_each_charged(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        sent = FAILED_ADMIN_LOGINS + 5
        answers = await asyncio.gather(
            *(client.get(f"{gateway.url}/admin/keys", headers=WRONG) for _ in range(sent))
        )
    codes = sorted(r.status_code for r in answers)
    assert codes == [401] * FAILED_ADMIN_LOGINS + [429] * 5


async def test_a_limited_address_is_refused_even_with_the_right_key(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        await fail(client, gateway.url, FAILED_ADMIN_LOGINS)
        right = await client.get(f"{gateway.url}/admin/keys", headers=ADMIN)
    assert right.status_code == 429


async def test_a_run_of_right_keys_never_trips_the_limit(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        await fail(client, gateway.url, FAILED_ADMIN_LOGINS - 1)
        for _ in range(3 * FAILED_ADMIN_LOGINS):
            assert (await client.get(f"{gateway.url}/admin/keys", headers=ADMIN)).status_code == 200
        assert await fail(client, gateway.url, 2) == [401, 429]


async def test_the_right_key_works_again_once_an_attempt_refills(make_gateway, mock, monkeypatch):
    monkeypatch.setattr(deps, "FAILED_ADMIN_LOGINS_PER_MINUTE", 600)
    gw = make_gateway(mock.url)
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        await fail(client, gw.url, FAILED_ADMIN_LOGINS + 3)
        await asyncio.sleep(0.3)
        assert (await client.get(f"{gw.url}/admin/keys", headers=ADMIN)).status_code == 200


async def test_forwarded_for_is_ignored_unless_trusted(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for n in range(FAILED_ADMIN_LOGINS):
            await fail(client, gateway.url, 1, **{"X-Forwarded-For": f"10.0.0.{n}"})
        r = await client.get(
            f"{gateway.url}/admin/keys", headers=WRONG | {"X-Forwarded-For": "10.9.9.9"}
        )
    assert r.status_code == 429


async def test_trusted_proxy_limits_each_client_by_the_last_forwarded_address(make_gateway, mock):
    gw = make_gateway(mock.url, trust_x_forwarded_for=True)
    attacker = {"X-Forwarded-For": "6.6.6.6, 10.0.0.1"}
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        await fail(client, gw.url, FAILED_ADMIN_LOGINS, **attacker)
        again = await fail(client, gw.url, 1, **attacker)
        spoofed = await fail(client, gw.url, 1, **{"X-Forwarded-For": "1.1.1.1, 10.0.0.1"})
        other = await fail(client, gw.url, 1, **{"X-Forwarded-For": "10.0.0.2"})
    assert again == [429] and spoofed == [429] and other == [401]


async def test_trusted_proxy_uses_the_last_value_across_multiple_forwarded_headers(
    make_gateway, mock
):
    gw = make_gateway(mock.url, trust_x_forwarded_for=True)
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for n in range(FAILED_ADMIN_LOGINS):
            r = await client.get(
                f"{gw.url}/admin/keys",
                headers=[
                    ("X-Admin-Key", WRONG["X-Admin-Key"]),
                    ("X-Forwarded-For", f"6.6.6.{n}"),
                    ("X-Forwarded-For", "10.0.0.1"),
                ],
            )
            assert r.status_code == 401
        blocked = await client.get(
            f"{gw.url}/admin/keys",
            headers=[
                ("X-Admin-Key", WRONG["X-Admin-Key"]),
                ("X-Forwarded-For", "1.1.1.1"),
                ("X-Forwarded-For", "10.0.0.1"),
            ],
        )
        other = await client.get(
            f"{gw.url}/admin/keys",
            headers=[
                ("X-Admin-Key", WRONG["X-Admin-Key"]),
                ("X-Forwarded-For", "10.0.0.1"),
                ("X-Forwarded-For", "10.0.0.2"),
            ],
        )
    assert blocked.status_code == 429 and other.status_code == 401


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


async def test_session_checks_the_key(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        right = await client.get(f"{gateway.url}/admin/session", headers=ADMIN)
        wrong = await client.get(f"{gateway.url}/admin/session", headers=WRONG)
    assert right.status_code == 200 and right.json() == {"ok": True}
    assert wrong.status_code == 401


async def test_api_docs_are_off_unless_asked_for(make_gateway, mock):
    off = make_gateway(mock.url)
    on = make_gateway(mock.url, api_docs=True)
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert (await client.get(f"{off.url}{path}")).status_code == 404
        assert (await client.get(f"{on.url}/openapi.json")).status_code == 200


async def test_metrics_token_follows_the_bearer_scheme(make_gateway, mock):
    gw = make_gateway(mock.url, metrics_token="scrape-secret")
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:

        async def scrape(header: str) -> int:
            r = await client.get(f"{gw.url}/metrics", headers={"Authorization": header})
            return r.status_code

        assert await scrape("bearer scrape-secret") == 200
        assert await scrape("BEARER scrape-secret") == 200
        assert await scrape("scrape-secret") == 401
        assert await scrape("Basic scrape-secret") == 401


async def test_admin_changes_are_logged_without_secrets(make_gateway, mock, capsys):
    gw = make_gateway(mock.url, log_level="INFO")
    created = await create_key(gw)
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        await client.post(f"{gw.url}/admin/providers/mock/disable", headers=ADMIN)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if "{" in line]
    actions = [(x["action"], x["target"]) for x in lines if x.get("msg") == "admin action"]
    assert actions == [("create_key", created["id"]), ("disable_provider", "mock")]
    text = " ".join(str(x) for x in lines)
    assert ADMIN_KEY not in text and created["key"] not in text
