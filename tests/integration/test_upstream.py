import asyncio
import json

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from tests.conftest import chat_body, create_key, post, stream_lines, usage_rows

pytestmark = pytest.mark.integration


def recording_upstream() -> tuple[FastAPI, list[dict]]:
    app = FastAPI()
    seen: list[dict] = []

    @app.post("/v1/chat/completions")
    async def completions(request: Request):
        seen.append(await request.json())
        message = {"role": "assistant", "content": "hi"}
        usage = {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}
        return {"choices": [{"index": 0, "message": message}], "usage": usage}

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return app, seen


async def test_upstream_gets_the_default_cap_when_client_sends_no_limit(
    start_upstream, make_gateway
):
    app, seen = recording_upstream()
    gw = make_gateway(start_upstream(app))
    key = (await create_key(gw))["key"]
    assert (await post(gw, key, chat_body())).status_code == 200
    assert seen[0]["max_tokens"] == gw.settings.default_max_tokens


async def test_client_sent_limit_is_passed_unchanged(start_upstream, make_gateway):
    app, seen = recording_upstream()
    gw = make_gateway(start_upstream(app))
    key = (await create_key(gw))["key"]
    assert (await post(gw, key, chat_body(max_completion_tokens=7))).status_code == 200
    assert seen[0]["max_completion_tokens"] == 7
    assert "max_tokens" not in seen[0]


async def test_stream_ttft_is_the_first_content_chunk_not_the_role_chunk(
    start_upstream, make_gateway
):
    app = FastAPI()

    def event(delta: dict) -> str:
        return f"data: {json.dumps({'choices': [{'index': 0, 'delta': delta}]})}\n\n"

    @app.post("/v1/chat/completions")
    async def completions():
        async def events():
            yield event({"role": "assistant"})
            await asyncio.sleep(0.5)
            yield event({"content": "hi"})
            yield "data: [DONE]\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    gw = make_gateway(start_upstream(app))
    key = (await create_key(gw))["key"]
    await stream_lines(gw, key, max_tokens=5)
    (row,) = await usage_rows(1)
    assert row["ttft_ms"] >= 450


def odd_upstream(answer: dict) -> FastAPI:
    app = FastAPI()

    @app.post("/v1/chat/completions")
    async def completions(request: Request):
        if not (await request.json()).get("stream"):
            return answer
        events = [json.dumps(answer | {"choices": [None]}), json.dumps(answer), "[DONE]"]
        return StreamingResponse(
            (f"data: {event}\n\n" for event in events), media_type="text/event-stream"
        )

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return app


@pytest.mark.parametrize("stream", [False, True])
async def test_tool_call_answer_without_usage_is_not_free(start_upstream, make_gateway, stream):
    call = {"index": 0, "id": "c1", "function": {"name": "lookup", "arguments": '{"q":"x"}'}}
    piece = {"role": "assistant", "content": None, "tool_calls": [call]}
    gw = make_gateway(
        start_upstream(odd_upstream({"choices": [{"message": piece, "delta": piece}]}))
    )
    created = await create_key(gw)
    if stream:
        _, lines = await stream_lines(gw, created["key"])
        assert lines[-1] == "data: [DONE]"
    else:
        assert (await post(gw, created["key"])).status_code == 200
    (row,) = await usage_rows(1)
    assert row["status"] == "ok" and row["tokens_estimated"]
    assert row["completion_tokens"] == 5  # 17 characters of id, name and arguments


async def test_answer_with_a_null_choice_is_passed_on_instead_of_a_500(
    start_upstream, make_gateway
):
    gw = make_gateway(start_upstream(odd_upstream({"choices": [None]})))
    created = await create_key(gw)
    r = await post(gw, created["key"])
    assert r.status_code == 200 and r.json() == {"choices": [None]}
    (row,) = await usage_rows(1)
    assert row["completion_tokens"] == 0
