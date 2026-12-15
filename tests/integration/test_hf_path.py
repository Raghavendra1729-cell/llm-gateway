import json
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from tests.conftest import chat_body, create_key, post, stream_lines, usage_rows
from tests.integration.test_routing import provider_states, wait_for_state

pytestmark = pytest.mark.integration

REPO_PROVIDERS = Path(__file__).parents[2] / "providers.yaml"
BREAKER_FAILURES = 3
USAGE = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
SCHEMA = {"type": "json_schema", "json_schema": {"name": "a", "schema": {"type": "object"}}}


def hf_model(alias: str) -> str:
    aliases = yaml.safe_load(REPO_PROVIDERS.read_text())["aliases"]
    return next(t["model"] for t in aliases[alias] if t["provider"] == "hf")


def chunk(content: str | None, **fields) -> str:
    choices = [{"index": 0, "delta": {"content": content}}] if content else []
    return (
        f"data: {json.dumps({'object': 'chat.completion.chunk', 'choices': choices, **fields})}\n\n"
    )


def create_hf_standin() -> FastAPI:
    app = FastAPI()
    seen: list[dict] = []
    answer: dict = {}

    @app.post("/v1/chat/completions")
    async def completions(request: Request):
        body = await request.json()
        seen.append({"authorization": request.headers.get("authorization"), "body": body})
        if answer.get("status"):
            return JSONResponse({"error": "nope"}, answer["status"], answer.get("headers"))
        if body.get("stream"):

            async def events():
                yield chunk("hel")
                yield chunk("lo")
                yield chunk(None, usage=USAGE)
                yield "data: [DONE]\n\n"

            return StreamingResponse(events(), media_type="text/event-stream")
        message = {"role": "assistant", "content": "hello"}
        return {"choices": [{"index": 0, "message": message}], "usage": USAGE}

    @app.get("/_seen")
    async def get_seen():
        return seen

    @app.post("/_answer")
    async def set_answer(request: Request):
        changes = await request.json()
        answer.clear()
        answer.update(changes)

    return app


@pytest.fixture
def hf_path(start_mocks, start_upstream, make_gateway, monkeypatch):
    sasta, local = start_mocks(2)
    hf_url = start_upstream(create_hf_standin())
    monkeypatch.setenv("HF_URL", hf_url)
    monkeypatch.setenv("HF_TOKEN", "hf_test_token")
    monkeypatch.setenv("SASTA_URL", sasta.url)
    monkeypatch.setenv("SASTA_SHARED_SECRET", "test-secret")
    monkeypatch.setenv("MOCK_URL", local.url)
    monkeypatch.setenv("MOCK_B_URL", local.url)
    gw = make_gateway(
        local.url,
        providers_file=str(REPO_PROVIDERS),
        health_interval_s=0.2,
        breaker_failures=BREAKER_FAILURES,
    )
    return gw, sasta, hf_url


def seen_by(hf_url: str) -> list[dict]:
    return httpx.get(f"{hf_url}/_seen").json()


def tell(hf_url: str, **answer) -> None:
    httpx.post(f"{hf_url}/_answer", json=answer).raise_for_status()


async def test_main_goes_to_hf_with_token_model_and_response_format(hf_path):
    gw, _, hf_url = hf_path
    key = (await create_key(gw))["key"]
    r = await post(gw, key, chat_body(model="main", response_format=SCHEMA))
    assert r.status_code == 200
    assert r.headers["x-gateway-provider"] == "hf"
    (request,) = seen_by(hf_url)
    assert request["authorization"] == "Bearer hf_test_token"
    assert request["body"]["model"] == hf_model("main")
    assert request["body"]["response_format"] == SCHEMA
    (row,) = await usage_rows(1)
    assert (row["prompt_tokens"], row["completion_tokens"]) == (11, 7)
    assert row["tokens_estimated"] is False


async def test_small_goes_to_hf_when_sasta_is_down(hf_path):
    gw, sasta, hf_url = hf_path
    await wait_for_state(gw, "sasta", "up")
    sasta.set_behaviour(down=True)
    await wait_for_state(gw, "sasta", "down")
    key = (await create_key(gw))["key"]
    r = await post(gw, key, chat_body(model="small"))
    assert r.headers["x-gateway-provider"] == "hf"
    assert seen_by(hf_url)[-1]["body"]["model"] == hf_model("small")


async def test_stream_through_hf_uses_the_last_chunk_usage(hf_path):
    gw, _, hf_url = hf_path
    key = (await create_key(gw))["key"]
    headers, lines = await stream_lines(gw, key, model="main")
    assert headers["x-gateway-provider"] == "hf"
    assert seen_by(hf_url)[0]["body"]["stream_options"]["include_usage"] is True
    assert lines[-1] == "data: [DONE]"
    assert sum('"content": "' in line for line in lines) == 2
    (row,) = await usage_rows(1)
    assert (row["prompt_tokens"], row["completion_tokens"]) == (11, 7)
    assert row["tokens_estimated"] is False


async def answered_by_sasta(gw, hf_url, key, status, headers=None, times=1):
    await wait_for_state(gw, "sasta", "up")
    tell(hf_url, status=status, headers=headers)
    for _ in range(times):
        r = await post(gw, key, chat_body(model="main"))
        assert r.status_code == 200
        assert r.headers["x-gateway-provider"] == "sasta"
        assert r.headers["x-gateway-failovers"] == "1"


@pytest.mark.parametrize("status", [401, 402])
async def test_rejected_credentials_mark_hf_down(hf_path, status):
    gw, _, hf_url = hf_path
    key = (await create_key(gw))["key"]
    await answered_by_sasta(gw, hf_url, key, status)
    assert (await provider_states(gw))["hf"]["state"] == "down"
    r = await post(gw, key, chat_body(model="main"))
    assert r.headers["x-gateway-failovers"] == "0"
    assert len(seen_by(hf_url)) == 1


@pytest.mark.parametrize(("status", "headers"), [(429, {"Retry-After": "7"}), (404, None)])
async def test_busy_or_wrong_model_does_not_count_against_hf(hf_path, status, headers):
    gw, _, hf_url = hf_path
    key = (await create_key(gw))["key"]
    await answered_by_sasta(gw, hf_url, key, status, headers, BREAKER_FAILURES + 2)
    hf = (await provider_states(gw))["hf"]
    assert hf["breaker"] == "closed"
    assert hf["state"] != "down"
    assert len(seen_by(hf_url)) == BREAKER_FAILURES + 2


async def test_503_opens_the_hf_breaker(hf_path):
    gw, _, hf_url = hf_path
    key = (await create_key(gw))["key"]
    await answered_by_sasta(gw, hf_url, key, 503, times=BREAKER_FAILURES)
    assert (await provider_states(gw))["hf"]["breaker"] == "open"
    r = await post(gw, key, chat_body(model="main"))
    assert r.headers["x-gateway-provider"] == "sasta"
    assert r.headers["x-gateway-failovers"] == "0"
    assert len(seen_by(hf_url)) == BREAKER_FAILURES
