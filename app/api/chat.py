import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.api.deps import RequireKey
from app.logging import request_id_var
from app.middleware import register_cleanup
from app.schemas.chat import ChatRequest
from app.services import chat

router = APIRouter()

CLIENT_CLOSED = 499


async def until_disconnected(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


@router.post("/v1/chat/completions")
async def chat_completions(request: Request, body: ChatRequest, key: RequireKey):
    # Starlette does not cancel a handler when the client leaves, so without this a
    # non-streaming call would keep the provider busy until it answered.
    call = chat.Call(request.app.state, key, body.model, request_id_var.get())
    register_cleanup(request.scope, call.close)
    work = asyncio.create_task(chat.handle(call, body))
    gone = asyncio.create_task(until_disconnected(request))
    try:
        await asyncio.wait({work, gone}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        gone.cancel()
        work.cancel()  # does nothing once it has finished
        # Let both tasks unwind first, so the request-end cleanup never races with handle().
        await asyncio.wait({work, gone})
    try:
        reply = await work
    except asyncio.CancelledError:
        return Response(status_code=CLIENT_CLOSED)
    if reply.stream is not None:
        return StreamingResponse(
            reply.stream, media_type="text/event-stream", headers=reply.headers
        )
    return JSONResponse(reply.payload, headers=reply.headers)


@router.get("/v1/models")
async def models(request: Request, key: RequireKey) -> dict:
    aliases = request.app.state.providers.aliases
    return {
        "object": "list",
        "data": [{"id": name, "object": "model", "owned_by": "gateway"} for name in aliases],
    }
