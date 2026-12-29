import asyncio
import json
import random
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from mock_provider.behaviour import Behaviour, Stats, answer_words, count_prompt_tokens


def sse(data: dict | str) -> bytes:
    payload = data if isinstance(data, str) else json.dumps(data)
    return f"data: {payload}\n\n".encode()


def error_body(status: int) -> dict:
    return {"error": {"message": f"mock error {status}", "type": "mock_error", "code": str(status)}}


def chunk(request_id: str, model: str, created: int, delta: dict, finish: str | None = None):
    return {
        "id": request_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


async def wait_unless_disconnected(request: Request, seconds: float) -> bool:
    """Sleep; return False if the client went away first."""
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        if await request.is_disconnected():
            return False
        await asyncio.sleep(min(0.05, left))
    return True


async def stream_answer(
    behaviour: Behaviour,
    stats: Stats,
    request_id: str,
    model: str,
    words: list[str],
    prompt_tokens: int,
    usage: bool,
):
    created = int(time.time())
    try:
        if behaviour.fail_after_tokens == 0:
            raise ConnectionResetError("mock dropped the stream")
        yield sse(chunk(request_id, model, created, {"role": "assistant"}))
        for i, word in enumerate(words):
            if behaviour.fail_after_tokens is not None and i >= behaviour.fail_after_tokens:
                raise ConnectionResetError("mock dropped the stream")
            if behaviour.tokens_per_second > 0 and i > 0:
                await asyncio.sleep(1 / behaviour.tokens_per_second)
            delta = {"content": word if i == 0 else " " + word}
            yield sse(chunk(request_id, model, created, delta))
            stats.completion_tokens_sent += 1
        yield sse(chunk(request_id, model, created, {}, "stop"))
        if usage:
            last = chunk(request_id, model, created, {})
            last["choices"] = []
            last["usage"] = {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": len(words),
                "total_tokens": prompt_tokens + len(words),
            }
            yield sse(last)
        yield sse("[DONE]")
        stats.completed += 1
    except (asyncio.CancelledError, GeneratorExit):
        stats.cancelled += 1
        raise
    finally:
        stats.active -= 1


def create_mock_app(behaviour: Behaviour | None = None) -> FastAPI:
    app = FastAPI(title="mock provider")
    behaviour = behaviour or Behaviour.from_env()
    stats = Stats()

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        body = await request.json()
        stats.requests += 1
        stats.last_body_keys = sorted(body)
        stats.request_ids.append(request.headers.get("x-request-id"))
        stats.shared_secret_seen.append("x-shared-secret" in request.headers)
        echo = {}
        if request.headers.get("x-request-id"):
            echo["X-Request-Id"] = request.headers["x-request-id"]

        stats.active += 1
        streaming = False
        try:
            if behaviour.down:
                return JSONResponse(error_body(503), status_code=503, headers=echo)
            slowest = max(behaviour.latency_max_ms or 0, behaviour.latency_ms)
            wait_ms = random.uniform(behaviour.latency_ms, slowest)
            delay = 3600 if behaviour.hang else wait_ms / 1000
            if delay and not await wait_unless_disconnected(request, delay):
                stats.cancelled += 1
                return JSONResponse(error_body(499), status_code=499)
            rate = behaviour.model_error_rates.get(body.get("model"), behaviour.error_rate)
            if random.random() < rate:
                status = behaviour.error_status
                return JSONResponse(error_body(status), status_code=status, headers=echo)

            messages = body.get("messages", [])
            prompt_tokens = count_prompt_tokens(messages)
            count = min(body.get("max_tokens") or 16, behaviour.max_words)
            words = answer_words(count, behaviour.text)
            request_id = f"mock-{uuid.uuid4().hex}"
            model = str(body.get("model") or "mock-1")
            stats.prompt_tokens_sent += prompt_tokens

            if body.get("stream"):
                include = (body.get("stream_options") or {}).get("include_usage", False)
                usage = bool(include) and behaviour.include_usage
                streaming = True
                return StreamingResponse(
                    stream_answer(behaviour, stats, request_id, model, words, prompt_tokens, usage),
                    media_type="text/event-stream",
                    headers=echo,
                )

            stats.completion_tokens_sent += len(words)
            stats.completed += 1
            result = {
                "id": request_id,
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": " ".join(words)},
                        "finish_reason": "stop",
                    }
                ],
            }
            if behaviour.include_usage:
                result["usage"] = {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": len(words),
                    "total_tokens": prompt_tokens + len(words),
                }
            return JSONResponse(result, headers=echo)
        except asyncio.CancelledError:
            stats.cancelled += 1
            raise
        finally:
            if not streaming:
                stats.active -= 1

    @app.get("/v1/models")
    async def models() -> dict:
        return {"object": "list", "data": [{"id": "mock-1", "object": "model", "owned_by": "mock"}]}

    @app.get("/health")
    async def health() -> JSONResponse:
        if behaviour.down:
            return JSONResponse({"status": "down"}, status_code=503)
        return JSONResponse({"status": "ok"})

    @app.post("/_mock/behaviour")
    async def set_behaviour(request: Request):
        try:
            changes = await request.json()
            if not isinstance(changes, dict):
                raise ValueError("body must be a JSON object")
            behaviour.update(changes)
        except (ValueError, ValidationError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return behaviour.model_dump()

    @app.post("/_mock/reset")
    async def reset() -> dict:
        behaviour.update(Behaviour.from_env().model_dump())
        stats.reset()
        return {"status": "reset"}

    @app.get("/_mock/stats")
    async def get_stats() -> dict:
        return stats.as_dict()

    return app
