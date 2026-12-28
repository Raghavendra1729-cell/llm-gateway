import asyncio
import time

import httpx
import pytest
from fastapi import FastAPI, Request

from tests.conftest import ADMIN_KEY, HTTP_TIMEOUT, chat_body, create_key, post

pytestmark = pytest.mark.integration


async def get_json(gw, path: str, **kwargs) -> dict:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(f"{gw.url}{path}", **kwargs)
    assert r.status_code == 200, r.text
    return r.json()


async def provider_states(gw) -> dict[str, dict]:
    body = await get_json(gw, "/admin/providers", headers={"X-Admin-Key": ADMIN_KEY})
    return {p["name"]: p for p in body}


async def wait_for_state(gw, name: str, state: str, timeout: float = 4) -> None:
    deadline = time.monotonic() + timeout
    while (await provider_states(gw))[name]["state"] != state:
        assert time.monotonic() < deadline, f"{name} never became {state}"
        await asyncio.sleep(0.05)


async def wait_out_cooldown(opened_seen: float, cooldown_s: float) -> None:
    """The breaker opened no later than `opened_seen`, so it allows a trial after this."""
    remaining = opened_seen + cooldown_s - time.monotonic()
    if remaining > 0:
        await asyncio.sleep(remaining + 0.05)


async def admin_post(gw, path: str) -> httpx.Response:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        return await client.post(f"{gw.url}{path}", headers={"X-Admin-Key": ADMIN_KEY})


async def test_breaker_opens_and_the_next_request_skips_the_provider(start_mocks, make_gateway):
    first, second = start_mocks(2)
    first.set_behaviour(error_rate=1)
    gw = make_gateway([first.url, second.url], breaker_failures=3)
    key = (await create_key(gw))["key"]
    for _ in range(3):
        r = await post(gw, key)
        assert r.status_code == 200 and r.headers["x-gateway-failovers"] == "1"
    assert first.stats()["requests"] == 3
    assert (await provider_states(gw))["mock"]["breaker"] == "open"

    r = await post(gw, key)
    assert r.status_code == 200
    assert r.headers["x-gateway-provider"] == "mock1"
    assert r.headers["x-gateway-failovers"] == "0"
    assert first.stats()["requests"] == 3


async def test_trial_after_the_cooldown_closes_the_breaker(start_mocks, make_gateway):
    first, second = start_mocks(2)
    first.set_behaviour(error_rate=1)
    gw = make_gateway([first.url, second.url], breaker_failures=2, breaker_cooldown_s=0.4)
    key = (await create_key(gw))["key"]
    for _ in range(2):
        await post(gw, key)
    assert (await provider_states(gw))["mock"]["breaker"] == "open"
    opened_seen = time.monotonic()
    first.set_behaviour(error_rate=0)
    await wait_out_cooldown(opened_seen, 0.4)
    r = await post(gw, key)
    assert r.headers["x-gateway-provider"] == "mock"
    assert (await provider_states(gw))["mock"]["breaker"] == "closed"


async def test_failed_trial_keeps_the_breaker_open(start_mocks, make_gateway):
    first, second = start_mocks(2)
    first.set_behaviour(error_rate=1)
    gw = make_gateway([first.url, second.url], breaker_failures=2, breaker_cooldown_s=0.4)
    key = (await create_key(gw))["key"]
    for _ in range(2):
        await post(gw, key)
    assert (await provider_states(gw))["mock"]["breaker"] == "open"
    opened_seen = time.monotonic()
    await wait_out_cooldown(opened_seen, 0.4)
    r = await post(gw, key)
    assert r.status_code == 200 and r.headers["x-gateway-failovers"] == "1"
    assert first.stats()["requests"] == 3
    assert (await provider_states(gw))["mock"]["breaker"] == "open"


async def test_provider_429_does_not_open_the_breaker(start_mocks, make_gateway):
    first, second = start_mocks(2)
    first.set_behaviour(error_rate=1, error_status=429)
    gw = make_gateway([first.url, second.url], breaker_failures=2)
    key = (await create_key(gw))["key"]
    for _ in range(4):
        r = await post(gw, key)
        assert r.status_code == 200 and r.headers["x-gateway-provider"] == "mock1"
    assert first.stats()["requests"] == 4
    assert (await provider_states(gw))["mock"]["breaker"] == "closed"


async def test_health_check_takes_a_down_provider_out_of_rotation(start_mocks, make_gateway):
    first, second = start_mocks(2)
    gw = make_gateway([first.url, second.url], health_interval_s=0.2)
    key = (await create_key(gw))["key"]
    await wait_for_state(gw, "mock", "up")
    first.set_behaviour(down=True)
    await wait_for_state(gw, "mock", "down")
    seen = first.stats()["requests"]
    for _ in range(10):
        r = await post(gw, key)
        assert r.status_code == 200
        assert r.headers["x-gateway-provider"] == "mock1"
        assert r.headers["x-gateway-failovers"] == "0"
    assert first.stats()["requests"] == seen
    first.set_behaviour(down=False)
    await wait_for_state(gw, "mock", "up")
    assert (await post(gw, key)).headers["x-gateway-provider"] == "mock"


async def test_manual_disable_moves_traffic_and_enable_brings_it_back(start_mocks, make_gateway):
    first, second = start_mocks(2)
    gw = make_gateway([first.url, second.url])
    key = (await create_key(gw))["key"]
    assert (await admin_post(gw, "/admin/providers/mock/disable")).status_code == 200
    assert (await provider_states(gw))["mock"]["state"] == "disabled"
    for _ in range(3):
        assert (await post(gw, key)).headers["x-gateway-provider"] == "mock1"
    assert first.stats()["requests"] == 0
    assert (await admin_post(gw, "/admin/providers/mock/enable")).status_code == 200
    assert (await post(gw, key)).headers["x-gateway-provider"] == "mock"

    headers = {"X-Admin-Key": ADMIN_KEY}
    deadline = time.monotonic() + 3
    while True:
        listed = {p["name"]: p for p in await get_json(gw, "/admin/providers", headers=headers)}
        events = [e["event"] for e in listed["mock"]["events"]]
        if len(events) >= 2 or time.monotonic() > deadline:
            break
        await asyncio.sleep(0.05)
    assert events == ["enabled", "disabled"]
    assert listed["mock"]["enabled"] is True and listed["mock"]["state"] in ("up", "unknown")


async def test_disabling_every_provider_gives_503(mock, make_gateway):
    gw = make_gateway(mock.url)
    key = (await create_key(gw))["key"]
    await admin_post(gw, "/admin/providers/mock/disable")
    r = await post(gw, key)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "no_provider_available"


async def test_unknown_provider_is_404_for_disable_and_enable(gateway):
    for action in ("disable", "enable"):
        r = await admin_post(gateway, f"/admin/providers/nope/{action}")
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "not_found"


async def test_status_shows_down_disabled_and_unconfigured(mock, make_gateway, tmp_path):
    providers = tmp_path / "states.yaml"
    providers.write_text(
        f"providers:\n  mock:\n    base_url: {mock.url}/v1\n    health_url: {mock.url}/health\n"
        f"  paid:\n    base_url: {mock.url}/v1\n    api_key_env: GATEWAY_TEST_UNSET_KEY\n"
        f"  spare:\n    base_url: {mock.url}/v1\n"
        "aliases:\n  mock: [{provider: mock, model: mock-1}, {provider: spare, model: mock-1}]\n"
    )
    gw = make_gateway(mock.url, providers_file=str(providers), health_interval_s=0.2)
    await wait_for_state(gw, "mock", "up")
    await admin_post(gw, "/admin/providers/spare/disable")
    states = await provider_states(gw)
    assert states["paid"]["state"] == "unconfigured"
    assert states["spare"]["state"] == "disabled"
    assert states["mock"]["breaker"] == "closed" and states["mock"]["since"]
    mock.set_behaviour(down=True)
    await wait_for_state(gw, "mock", "down")


async def test_health_check_sends_the_provider_headers(
    start_upstream, make_gateway, tmp_path, monkeypatch
):
    monkeypatch.setenv("PING_TEST_KEY", "sk-secret")
    seen: list[str | None] = []
    auth_seen: list[str | None] = []
    app = FastAPI()

    @app.get("/health")
    async def health(request: Request) -> dict:
        seen.append(request.headers.get("x-shared-secret"))
        auth_seen.append(request.headers.get("authorization"))
        return {"status": "ok"}

    url = start_upstream(app)
    providers = tmp_path / "secret.yaml"
    providers.write_text(
        f"providers:\n  sasta:\n    base_url: {url}/v1\n    health_url: {url}/health\n"
        "    api_key_env: PING_TEST_KEY\n    headers: {X-Shared-Secret: s3cret}\n"
        "aliases:\n  small: [{provider: sasta, model: m}]\n"
    )
    make_gateway(url, providers_file=str(providers), health_interval_s=0.2)
    deadline = time.monotonic() + 3
    while not seen and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    assert seen and seen[0] == "s3cret"
    assert auth_seen[0] is None


async def test_enable_brings_back_a_provider_that_rejected_its_token(
    start_mocks, make_gateway, tmp_path
):
    first, second = start_mocks(2)
    first.set_behaviour(error_rate=1, error_status=401)
    providers = tmp_path / "no-health.yaml"
    providers.write_text(
        "providers:\n"
        f"  hf:\n    base_url: {first.url}/v1\n    timeout_s: 2\n"
        f"  backup:\n    base_url: {second.url}/v1\n    timeout_s: 2\n"
        "aliases:\n  mock: [{provider: hf, model: m}, {provider: backup, model: m}]\n"
    )
    gw = make_gateway(first.url, providers_file=str(providers))
    key = (await create_key(gw))["key"]
    assert (await post(gw, key)).headers["x-gateway-provider"] == "backup"
    assert (await provider_states(gw))["hf"]["state"] == "down"
    assert (await post(gw, key)).headers["x-gateway-provider"] == "backup"
    assert first.stats()["requests"] == 1
    first.set_behaviour(error_rate=0)
    assert (await admin_post(gw, "/admin/providers/hf/enable")).status_code == 200
    assert (await provider_states(gw))["hf"]["state"] == "unknown"
    assert (await post(gw, key)).headers["x-gateway-provider"] == "hf"


async def test_credentials_rejected_marks_the_provider_down(start_mocks, make_gateway):
    first, second = start_mocks(2)
    first.set_behaviour(error_rate=1, error_status=401)
    gw = make_gateway([first.url, second.url], health_interval_s=60)
    key = (await create_key(gw))["key"]
    r = await post(gw, key, chat_body())
    assert r.headers["x-gateway-provider"] == "mock1"
    assert (await provider_states(gw))["mock"]["state"] == "down"
    await post(gw, key)
    assert first.stats()["requests"] == 1


async def test_repeated_provider_400s_from_one_key_leave_the_breaker_closed(mock, gateway):
    key = (await create_key(gateway))["key"]
    mock.set_behaviour(error_rate=1, error_status=400)
    for _ in range(gateway.settings.breaker_failures * 2):
        assert (await post(gateway, key)).status_code == 400
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(f"{gateway.url}/admin/providers", headers={"X-Admin-Key": ADMIN_KEY})
    mock_state = next(p for p in r.json() if p["name"] == "mock")
    assert mock_state["breaker"] == "closed"
    mock.set_behaviour(error_rate=0)
    assert (await post(gateway, key)).status_code == 200


async def test_public_status_shows_only_name_health_and_last_seen(mock, gateway):
    key = (await create_key(gateway))["key"]
    assert (await post(gateway, key)).status_code == 200
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(f"{gateway.url}/v1/status")
    assert r.status_code == 200
    assert set(r.json()) == {"version", "providers"}
    (entry,) = r.json()["providers"]
    assert set(entry) == {"name", "healthy", "state", "last_seen"}
    assert entry["name"] == "mock" and entry["healthy"] is True and entry["last_seen"]
    assert mock.url.split("//")[1] not in r.text


async def test_metrics_need_the_token_when_one_is_set(mock, make_gateway):
    gw = make_gateway(mock.url, metrics_token="scrape-secret")
    key = await create_key(gw)
    await post(gw, key["key"], chat_body(user="visitor-42"))
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        missing = await client.get(f"{gw.url}/metrics")
        wrong = await client.get(f"{gw.url}/metrics", headers={"Authorization": "Bearer nope"})
        right = await client.get(
            f"{gw.url}/metrics", headers={"Authorization": "Bearer scrape-secret"}
        )
    assert missing.status_code == 401 and wrong.status_code == 401
    assert right.status_code == 200 and "gateway_requests_total" in right.text
    for secret in (key["key"], key["key"][:10], key["id"], "visitor-42"):
        assert secret not in right.text
