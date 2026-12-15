import json

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from app.errors import install_error_handlers
from app.middleware import RequestContextMiddleware
from tests.conftest import LiveServer

LIMIT = 100


@pytest.fixture
def server():
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware, max_body_bytes=LIMIT)
    install_error_handlers(app)

    @app.post("/echo-size")
    async def echo_size(request: Request) -> dict:
        return {"size": len(await request.body())}

    @app.post("/parsed")
    async def parsed(body: dict) -> dict:
        return {"keys": len(body)}

    @app.post("/stream")
    async def stream(request: Request) -> StreamingResponse:
        await request.body()

        async def parts():
            for i in range(5):
                yield f"data: {i}\n\n".encode()

        return StreamingResponse(parts(), media_type="text/event-stream")

    live = LiveServer(app)
    live.start()
    yield live
    live.stop()


def chunks(total: int, size: int = 30):
    sent = 0
    while sent < total:
        yield b"x" * min(size, total - sent)
        sent += size


def test_chunked_body_over_limit_gets_413(server):
    r = httpx.post(f"{server.url}/echo-size", content=chunks(500))
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "request_too_large"
    assert "x-request-id" in r.headers


def test_chunked_body_over_limit_gets_413_when_fastapi_parses_it(server):
    r = httpx.post(
        f"{server.url}/parsed",
        content=chunks(500),
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 413


def test_chunked_body_under_limit_is_read_in_full(server):
    r = httpx.post(f"{server.url}/echo-size", content=chunks(90))
    assert r.status_code == 200
    assert r.json() == {"size": 90}


async def test_non_numeric_content_length_gets_400():
    reached_app = False

    async def app(scope, receive, send):
        nonlocal reached_app
        reached_app = True

    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": [(b"content-length", b"abc")],
    }
    await RequestContextMiddleware(app, max_body_bytes=LIMIT)(scope, receive, send)
    assert not reached_app
    assert sent[0]["status"] == 400
    assert json.loads(sent[1]["body"])["error"]["code"] == "invalid_request"


def test_streaming_response_still_works(server):
    with httpx.stream("POST", f"{server.url}/stream", content=chunks(50)) as r:
        lines = [line for line in r.iter_lines() if line]
    assert r.status_code == 200
    assert lines == [f"data: {i}" for i in range(5)]
