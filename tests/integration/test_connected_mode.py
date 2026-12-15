from pathlib import Path

import pytest

from tests.conftest import chat_body, create_key, post
from tests.integration.test_routing import provider_states, wait_for_state

pytestmark = pytest.mark.integration

REPO_PROVIDERS = Path(__file__).parents[2] / "providers.yaml"


@pytest.fixture
def connected(start_mocks, make_gateway, monkeypatch):
    sasta, local = start_mocks(2)
    monkeypatch.setenv("SASTA_URL", sasta.url)
    monkeypatch.setenv("SASTA_SHARED_SECRET", "test-secret")
    monkeypatch.setenv("MOCK_URL", local.url)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    gw = make_gateway(local.url, providers_file=str(REPO_PROVIDERS), health_interval_s=0.2)
    return gw, sasta, local


async def test_small_goes_to_sasta_with_the_shared_secret(connected):
    gw, sasta, _ = connected
    await wait_for_state(gw, "sasta", "up")
    key = (await create_key(gw))["key"]
    r = await post(gw, key, chat_body(model="small", user="visitor-1"))
    assert r.status_code == 200
    assert r.headers["x-gateway-provider"] == "sasta"
    stats = sasta.stats()
    assert stats["shared_secret_seen"][-1] is True
    assert "user" in stats["last_body_keys"]


async def test_main_uses_sasta_while_hf_has_no_token(connected):
    gw, _, _ = connected
    key = (await create_key(gw))["key"]
    await wait_for_state(gw, "sasta", "up")
    r = await post(gw, key, chat_body(model="main"))
    assert r.status_code == 200
    assert r.headers["x-gateway-provider"] == "sasta"
    assert (await provider_states(gw))["hf"]["state"] == "unconfigured"


async def test_main_has_no_provider_when_sasta_is_down_and_hf_has_no_token(connected):
    gw, sasta, _ = connected
    key = (await create_key(gw))["key"]
    await wait_for_state(gw, "sasta", "up")
    sasta.set_behaviour(down=True)
    await wait_for_state(gw, "sasta", "down")
    r = await post(gw, key, chat_body(model="main"))
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "no_provider_available"


async def test_small_has_no_provider_when_sasta_is_down_and_hf_has_no_token(connected):
    gw, sasta, _ = connected
    key = (await create_key(gw))["key"]
    await wait_for_state(gw, "sasta", "up")
    sasta.set_behaviour(down=True)
    await wait_for_state(gw, "sasta", "down")
    before = sasta.stats()["requests"]
    responses = [await post(gw, key, chat_body(model="small")) for _ in range(5)]
    assert {r.status_code for r in responses} == {503}
    assert {r.json()["error"]["code"] for r in responses} == {"no_provider_available"}
    assert sasta.stats()["requests"] == before
