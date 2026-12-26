import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse

from app.clients import provider
from tests.conftest import (
    ADMIN_KEY,
    HTTP_TIMEOUT,
    chat_body,
    create_key,
    post,
    stream_lines,
    usage_rows,
    write_providers_with,
)

pytestmark = pytest.mark.integration


async def test_failover_to_second_mock_on_500(start_mocks, make_gateway):
    first, second = start_mocks(2)
    first.set_behaviour(error_rate=1)
    gw = make_gateway([first.url, second.url])
    key = (await create_key(gw))["key"]
    r = await post(gw, key)
    assert r.status_code == 200
    assert r.headers["x-gateway-provider"] == "mock1"
    assert r.headers["x-gateway-failovers"] == "1"
    assert first.stats()["requests"] == 1
    assert second.stats()["completed"] == 1
    rows = await usage_rows(1)
    assert rows[0]["provider"] == "mock1" and rows[0]["failovers"] == 1


async def test_stream_failover_before_first_chunk(start_mocks, make_gateway):
    first, second = start_mocks(2)
    first.set_behaviour(down=True)
    gw = make_gateway([first.url, second.url])
    key = (await create_key(gw))["key"]
    headers, lines = await stream_lines(gw, key, max_tokens=2)
    assert headers["x-gateway-provider"] == "mock1"
    assert lines[-1] == "data: [DONE]"


async def test_all_providers_failing_gives_502_and_refunds(start_mocks, make_gateway):
    (only,) = start_mocks(1)
    only.set_behaviour(error_rate=1)
    gw = make_gateway(only.url)
    created = await create_key(gw, tpm_limit=1000)
    r = await post(gw, created["key"], chat_body(max_tokens=100))
    assert r.status_code == 502
    assert r.json()["error"]["code"] == "upstream_error"
    only.set_behaviour(error_rate=0)
    ok = await post(gw, created["key"], chat_body(max_tokens=2))
    assert int(ok.headers["x-ratelimit-remaining-tokens"]) > 990 - 5
    rows = await usage_rows(2)
    assert rows[0]["status"] == "upstream_error"
    assert rows[0]["failovers"] == 0  # nothing to move to, as the failover metric counts it
    assert rows[0]["completion_tokens"] == 0
    assert rows[0]["provider"] == "mock" and rows[0]["model"] == "mock-1"


async def test_slow_provider_times_out_with_504(mock, make_gateway, tmp_path):
    mock.set_behaviour(hang=True)
    providers = write_providers_with(tmp_path / "slow.yaml", [mock.url], timeout_s=1)
    gw = make_gateway(mock.url, providers_file=providers)
    key = (await create_key(gw))["key"]
    r = await post(gw, key)
    assert r.status_code == 504
    assert r.json()["error"]["code"] == "upstream_timeout"
    assert (await usage_rows(1))[0]["status"] == "upstream_timeout"


async def test_stream_drop_gives_error_event_and_stream_error_row(mock, make_gateway):
    mock.set_behaviour(fail_after_tokens=3)
    gw = make_gateway(mock.url)
    key = (await create_key(gw))["key"]
    _, lines = await stream_lines(gw, key, max_tokens=10)
    assert lines[-1] == "data: [DONE]"
    assert json.loads(lines[-2][6:])["error"]["code"] == "upstream_error"
    row = (await usage_rows(1))[0]
    assert row["status"] == "stream_error"
    assert row["completion_tokens"] > 0
    assert row["tokens_estimated"] is True


async def test_stream_idle_longer_than_timeout_s_ends_with_error_event(
    mock, make_gateway, tmp_path
):
    mock.set_behaviour(tokens_per_second=0.5)
    providers = write_providers_with(tmp_path / "idle.yaml", [mock.url], timeout_s=1)
    gw = make_gateway(mock.url, providers_file=providers)
    key = (await create_key(gw))["key"]
    _, lines = await stream_lines(gw, key, max_tokens=10)
    assert json.loads(lines[-2][6:])["error"]["code"] == "upstream_error"
    assert lines[-1] == "data: [DONE]"
    assert (await usage_rows(1))[0]["status"] == "stream_error"


async def test_stream_max_seconds_ends_with_error_event(mock, make_gateway):
    mock.set_behaviour(tokens_per_second=2)
    gw = make_gateway(mock.url, stream_max_seconds=1)
    key = (await create_key(gw))["key"]
    _, lines = await stream_lines(gw, key, max_tokens=20)
    assert json.loads(lines[-2][6:])["error"]["code"] == "upstream_error"
    assert lines[-1] == "data: [DONE]"
    assert (await usage_rows(1))[0]["status"] == "stream_error"


async def test_provider_429_with_nothing_else_left_is_relayed_with_retry_after(mock, make_gateway):
    mock.set_behaviour(error_rate=1, error_status=429)
    gw = make_gateway(mock.url)
    key = (await create_key(gw))["key"]
    r = await post(gw, key)
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) >= 1
    assert r.json()["error"]["code"] == "rate_limit_exceeded"
    assert (await usage_rows(1))[0]["status"] == "upstream_error"


async def test_provider_400_fails_over_to_the_next_provider(start_mocks, make_gateway):
    first, second = start_mocks(2)
    first.set_behaviour(error_rate=1, error_status=400)
    gw = make_gateway([first.url, second.url])
    key = (await create_key(gw))["key"]
    for _ in range(gw.settings.breaker_failures + 1):
        r = await post(gw, key)
        assert r.status_code == 200
        assert r.headers["x-gateway-provider"] == "mock1"
    assert await breaker_of(gw, "mock") == "closed"


async def test_provider_400_from_the_last_provider_is_relayed(start_mocks, make_gateway):
    first, second = start_mocks(2)
    first.set_behaviour(error_rate=1, error_status=400)
    second.set_behaviour(error_rate=1, error_status=400)
    gw = make_gateway([first.url, second.url])
    created = await create_key(gw, tpm_limit=1000)
    r = await post(gw, created["key"], chat_body(max_tokens=100))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "upstream_rejected"
    assert first.stats()["requests"] == 1 and second.stats()["requests"] == 1
    assert await breaker_of(gw, "mock") == "closed"
    row = (await usage_rows(1))[0]
    assert row["status"] == "upstream_rejected"
    assert row["completion_tokens"] == 0
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        listed = await client.get(f"{gw.url}/admin/keys", headers={"X-Admin-Key": ADMIN_KEY})
    assert listed.json()[0]["tokens_used_today"] == 0


async def test_provider_401_fails_over_to_the_next_provider(start_mocks, make_gateway):
    first, second = start_mocks(2)
    first.set_behaviour(error_rate=1, error_status=401)
    gw = make_gateway([first.url, second.url])
    key = (await create_key(gw))["key"]
    r = await post(gw, key)
    assert r.status_code == 200
    assert r.headers["x-gateway-provider"] == "mock1"
    assert r.headers["x-gateway-failovers"] == "1"


def first_event_app(first: bytes) -> FastAPI:
    app = FastAPI()

    @app.post("/v1/chat/completions")
    async def chat():
        async def body():
            yield first
            yield b"data: [DONE]\n\n"

        return StreamingResponse(body(), media_type="text/event-stream")

    return app


def done_first_app() -> FastAPI:
    return first_event_app(b"data: [DONE]\n\n")


async def test_stream_that_starts_with_done_fails_over(mock, make_gateway, start_upstream):
    gw = make_gateway([start_upstream(done_first_app()), mock.url])
    key = (await create_key(gw))["key"]
    headers, lines = await stream_lines(gw, key, max_tokens=2)
    assert headers["x-gateway-provider"] == "mock1"
    assert headers["x-gateway-failovers"] == "1"
    assert any("tok0" in line for line in lines)


async def breaker_of(gw, name: str) -> str:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(f"{gw.url}/admin/providers", headers={"X-Admin-Key": ADMIN_KEY})
    return next(p["breaker"] for p in r.json() if p["name"] == name)


async def test_server_error_first_event_fails_over_and_counts_against_the_breaker(
    mock, make_gateway, start_upstream
):
    error = b'data: {"error": {"message": "model overloaded", "type": "server_error"}}\n\n'
    gw = make_gateway([start_upstream(first_event_app(error)), mock.url])
    key = (await create_key(gw))["key"]
    headers, lines = await stream_lines(gw, key, max_tokens=2)
    assert headers["x-gateway-provider"] == "mock1"
    assert headers["x-gateway-failovers"] == "1"
    assert not any("overloaded" in line for line in lines)
    assert any("tok0" in line for line in lines)
    for _ in range(gw.settings.breaker_failures - 1):
        await stream_lines(gw, key, max_tokens=2)
    assert await breaker_of(gw, "mock") == "open"


def caller_error_app() -> FastAPI:
    """Answers 200 with a request-caused error when the prompt says "bad", else a normal answer."""
    app = FastAPI()

    @app.post("/v1/chat/completions")
    async def chat(body: dict):
        if body["messages"][0]["content"] == "bad":
            error = {
                "message": "too long",
                "type": "invalid_request_error",
                "code": "context_length_exceeded",
            }
            return {"error": error}
        message = {"role": "assistant", "content": "fine"}
        return {"choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}

    return app


async def test_request_caused_error_bodies_fail_over_and_leave_the_breaker_closed(
    mock, make_gateway, start_upstream
):
    gw = make_gateway([start_upstream(caller_error_app()), mock.url])
    key = (await create_key(gw))["key"]
    bad = chat_body(messages=[{"role": "user", "content": "bad"}])
    for _ in range(gw.settings.breaker_failures + 1):
        r = await post(gw, key, bad)
        assert r.status_code == 200
        assert r.headers["x-gateway-provider"] == "mock1"
    assert await breaker_of(gw, "mock") == "closed"


async def test_request_caused_error_body_from_the_only_provider_goes_to_the_caller(
    make_gateway, start_upstream
):
    gw = make_gateway([start_upstream(caller_error_app())])
    key = (await create_key(gw))["key"]
    bad = chat_body(messages=[{"role": "user", "content": "bad"}])
    for _ in range(gw.settings.breaker_failures + 1):
        r = await post(gw, key, bad)
        assert r.status_code == 400
        assert r.json()["error"]["code"] == "upstream_rejected"
    assert await breaker_of(gw, "mock") == "closed"


async def test_200_with_a_server_error_body_fails_over(mock, make_gateway, start_upstream):
    app = FastAPI()

    @app.post("/v1/chat/completions")
    async def chat():
        return {"error": {"message": "model overloaded", "code": 503}}

    gw = make_gateway([start_upstream(app), mock.url])
    key = (await create_key(gw))["key"]
    r = await post(gw, key)
    assert r.status_code == 200
    assert r.headers["x-gateway-provider"] == "mock1"
    assert "choices" in r.json()


async def test_alias_without_usable_provider_is_503_and_costs_nothing(mock, make_gateway, tmp_path):
    providers = tmp_path / "dead.yaml"
    providers.write_text(
        f"providers:\n  mock:\n    base_url: {mock.url}/v1\n"
        f"  paid:\n    base_url: {mock.url}/v1\n    api_key_env: GATEWAY_TEST_UNSET_KEY\n"
        "aliases:\n  mock: [{provider: mock, model: mock-1}]\n"
        "  dead: [{provider: paid, model: mock-1}]\n"
    )
    gw = make_gateway(mock.url, providers_file=str(providers))
    key = (await create_key(gw, rpm_limit=10))["key"]
    first = await post(gw, key)
    dead = await post(gw, key, chat_body(model="dead"))
    second = await post(gw, key)
    assert dead.status_code == 503
    assert dead.json()["error"]["code"] == "no_provider_available"
    assert first.headers["x-ratelimit-remaining-requests"] == "9"
    assert second.headers["x-ratelimit-remaining-requests"] == "8"
    assert len(await usage_rows(2)) == 2


def providers_file(tmp_path, urls: list[str], first_supports: str) -> str:
    path = write_providers_with(tmp_path / "caps.yaml", urls)
    text = Path(path).read_text()
    first = "    first_token_timeout_s: 2\n"
    text = text.replace(first, first + f"    supports: {first_supports}\n", 1)
    Path(path).write_text(text)
    return path


TOOLS = [{"type": "function", "function": {"name": "f", "parameters": {"type": "object"}}}]


async def test_tools_request_skips_a_provider_that_does_not_support_tools(
    start_mocks, make_gateway, tmp_path
):
    first, second = start_mocks(2)
    providers = providers_file(tmp_path, [first.url, second.url], "[]")
    gw = make_gateway([first.url, second.url], providers_file=providers)
    key = (await create_key(gw))["key"]
    r = await post(gw, key, chat_body(tools=TOOLS))
    assert r.status_code == 200
    assert r.headers["x-gateway-provider"] == "mock1"
    assert r.headers["x-gateway-failovers"] == "0"
    assert first.stats()["requests"] == 0
    plain = await post(gw, key)
    assert plain.headers["x-gateway-provider"] == "mock"


async def test_tools_request_is_a_400_when_no_provider_supports_tools(
    start_mocks, make_gateway, tmp_path
):
    (only,) = start_mocks(1)
    providers = providers_file(tmp_path, [only.url], "[]")
    gw = make_gateway(only.url, providers_file=providers)
    key = (await create_key(gw))["key"]
    r = await post(gw, key, chat_body(tools=TOOLS))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request"
    assert "no provider for model mock supports tools" in r.json()["error"]["message"]
    assert only.stats()["requests"] == 0


async def test_a_hung_provider_does_not_use_up_the_connections_of_the_next_one(
    start_mocks, make_gateway, monkeypatch
):
    monkeypatch.setattr(provider, "MAX_CONNECTIONS", 5)
    monkeypatch.setattr(provider, "POOL_WAIT_S", 0.5)
    first, second = start_mocks(2)
    first.set_behaviour(hang=True)
    gw = make_gateway([first.url, second.url])
    key = (await create_key(gw))["key"]
    answers = await asyncio.gather(*(post(gw, key) for _ in range(15)))
    assert [r.status_code for r in answers] == [200] * 15
    assert {r.headers["x-gateway-provider"] for r in answers} == {"mock1"}
    assert await breaker_of(gw, "mock1") == "closed"


def error_after_text_app(error: bytes) -> FastAPI:
    return first_event_app(b'data: {"choices": [{"delta": {"content": "Hel"}}]}\n\n' + error)


@pytest.mark.parametrize(
    ("kind", "breaker"), [("server_error", "open"), ("invalid_request_error", "closed")]
)
async def test_an_error_event_in_the_middle_of_a_stream_is_a_failed_stream(
    mock, make_gateway, start_upstream, kind, breaker
):
    error = b'data: {"error": {"message": "secret detail", "type": "%s"}}\n\n' % kind.encode()
    gw = make_gateway([start_upstream(error_after_text_app(error)), mock.url])
    key = (await create_key(gw))["key"]
    for _ in range(gw.settings.breaker_failures):
        _, lines = await stream_lines(gw, key, max_tokens=2)
    assert "Hel" in lines[0]
    assert json.loads(lines[-2][6:])["error"]["code"] == "upstream_error"
    assert lines[-1] == "data: [DONE]"
    assert not any("secret detail" in line for line in lines)
    assert {row["status"] for row in await usage_rows(5)} == {"stream_error"}
    assert await breaker_of(gw, "mock") == breaker


@pytest.mark.parametrize(
    "beside",
    [
        {"choices": [{"delta": {"content": "lo"}}]},
        {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 1}},
    ],
    ids=["text", "usage"],
)
async def test_an_error_sent_together_with_text_or_usage_fails_the_stream(
    make_gateway, start_upstream, beside
):
    error = {"error": {"message": "secret detail", "type": "server_error"}} | beside
    app = error_after_text_app(f"data: {json.dumps(error)}\n\n".encode())
    gw = make_gateway(start_upstream(app))
    key = (await create_key(gw))["key"]
    _, lines = await stream_lines(gw, key, max_tokens=2)
    assert not any("secret detail" in line for line in lines)
    assert json.loads(lines[-2][6:])["error"]["code"] == "upstream_error"
    assert (await usage_rows(1))[0]["status"] == "stream_error"


@pytest.mark.parametrize("stream", [False, True])
async def test_a_burst_that_fills_our_own_pool_is_a_retryable_503_and_not_a_provider_failure(
    mock, make_gateway, monkeypatch, stream
):
    monkeypatch.setattr(provider, "MAX_CONNECTIONS", 2)
    monkeypatch.setattr(provider, "POOL_WAIT_S", 0.2)
    mock.set_behaviour(latency_ms=1000)
    gw = make_gateway(mock.url)
    key = (await create_key(gw))["key"]
    body = chat_body(stream=stream)
    answers = await asyncio.gather(*(post(gw, key, body) for _ in range(12)))
    assert sorted(r.status_code for r in answers) == [200] * 2 + [503] * 10
    refused = next(r for r in answers if r.status_code == 503)
    assert refused.json()["error"]["code"] == "no_provider_available"
    assert "connection" in refused.json()["error"]["message"]
    assert int(refused.headers["retry-after"]) >= 1
    assert await breaker_of(gw, "mock") == "closed"
