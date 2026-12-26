import json

import httpx
import pytest
from openai import AsyncOpenAI

from tests.conftest import HTTP_TIMEOUT, auth, chat_body, create_key, post, usage_rows

pytestmark = pytest.mark.integration


async def test_non_stream_answer_and_headers(gateway):
    key = (await create_key(gateway))["key"]
    r = await post(gateway, key, chat_body(max_tokens=5))
    assert r.status_code == 200
    data = r.json()
    assert data["choices"][0]["message"]["content"] == "tok0 tok1 tok2 tok3 tok4"
    assert data["usage"] == {"prompt_tokens": 2, "completion_tokens": 5, "total_tokens": 7}
    assert r.headers["x-gateway-provider"] == "mock"
    assert r.headers["x-gateway-failovers"] == "0"
    assert r.headers["x-gateway-request-id"].startswith("gw_")


async def test_stream_answer_ends_with_done(gateway):
    key = (await create_key(gateway))["key"]
    async with (
        httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client,
        client.stream(
            "POST",
            f"{gateway.url}/v1/chat/completions",
            json=chat_body(stream=True, max_tokens=3),
            headers=auth(key),
        ) as r,
    ):
        assert r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["x-gateway-provider"] == "mock"
        lines = [line async for line in r.aiter_lines() if line]
    assert lines[-1] == "data: [DONE]"
    text = "".join(
        json.loads(line[6:])["choices"][0]["delta"].get("content", "") for line in lines[:-2]
    )
    assert text == "tok0 tok1 tok2"


async def test_openai_client_non_stream_and_stream(gateway):
    key = (await create_key(gateway))["key"]
    client = AsyncOpenAI(base_url=f"{gateway.url}/v1", api_key=key)
    answer = await client.chat.completions.create(
        model="mock", messages=[{"role": "user", "content": "hi"}], max_tokens=4
    )
    assert answer.choices[0].message.content == "tok0 tok1 tok2 tok3"
    stream = await client.chat.completions.create(
        model="mock",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=4,
        stream=True,
        stream_options={"include_usage": True},
    )
    text, usage = "", None
    async for chunk in stream:
        if chunk.choices:
            text += chunk.choices[0].delta.content or ""
        if chunk.usage:
            usage = chunk.usage
    assert text == "tok0 tok1 tok2 tok3"
    assert usage.completion_tokens == 4


async def test_unknown_alias_is_400(gateway):
    key = (await create_key(gateway))["key"]
    r = await post(gateway, key, chat_body(model="nope"))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request"


async def test_missing_and_bad_key_are_401(gateway):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        none = await client.post(f"{gateway.url}/v1/chat/completions", json=chat_body())
    bad = await post(gateway, "gw_" + "x" * 32)
    assert none.status_code == 401
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "invalid_api_key"


async def test_request_id_reaches_provider_and_comes_back(gateway, mock):
    key = (await create_key(gateway))["key"]
    r = await post(gateway, key, headers={"X-Request-Id": "abc-123"})
    assert r.headers["x-request-id"] == "abc-123"
    assert "abc-123" in mock.stats()["request_ids"]


async def test_unknown_body_fields_reach_provider(gateway, mock):
    key = (await create_key(gateway))["key"]
    await post(gateway, key, chat_body(top_p=0.5, user="visitor-1", custom_field={"a": 1}))
    keys = mock.stats()["last_body_keys"]
    assert {"top_p", "user", "custom_field", "model", "messages"} <= set(keys)


async def test_models_lists_aliases(gateway):
    key = (await create_key(gateway))["key"]
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(f"{gateway.url}/v1/models", headers=auth(key))
        anon = await client.get(f"{gateway.url}/v1/models")
    assert [m["id"] for m in r.json()["data"]] == ["mock"]
    assert anon.status_code == 401


async def test_usage_row_written_for_success(gateway):
    created = await create_key(gateway)
    r = await post(gateway, created["key"], headers={"X-Request-Id": "client-1"})
    rows = await usage_rows(1)
    assert rows[0]["status"] == "ok"
    assert rows[0]["client_request_id"] == "client-1"
    assert rows[0]["request_id"] == r.headers["x-gateway-request-id"]
    assert rows[0]["provider"] == "mock"
    assert rows[0]["tokens_estimated"] is False
    assert str(rows[0]["key_id"]) == created["id"]


async def test_a_body_that_is_not_json_says_so(gateway):
    key = (await create_key(gateway))["key"]
    headers = auth(key) | {"Content-Type": "application/json"}
    async with httpx.AsyncClient() as client:
        r = await client.post(f"{gateway.url}/v1/chat/completions", content="{bad", headers=headers)
    assert (r.status_code, r.json()["error"]["message"]) == (400, "the body is not valid JSON")
