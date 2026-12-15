import asyncio
import json
from contextlib import AsyncExitStack
from types import SimpleNamespace

import pytest
from starlette.responses import StreamingResponse

from app.middleware import RequestContextMiddleware, register_cleanup
from app.services import proxy
from app.services.chat import Call
from app.services.limiter import Admission
from app.services.metrics import Metrics
from app.services.proxy import OpenStream
from app.services.usage import UsageWriter


class FakeStack:
    closed = 0

    async def aclose(self):
        self.closed += 1


class FakeLimiter:
    def __init__(self):
        self.settled = []

    async def settle(self, admission, actual, refund_requests=False):
        self.settled.append(actual)


def a_call() -> Call:
    state = SimpleNamespace(
        usage=UsageWriter(None, 10), limiter=FakeLimiter(), background=set(), metrics=Metrics()
    )
    key = SimpleNamespace(id="k", key_prefix="gw_abc")
    call = Call(state, key, "mock", "client-1")
    call.result.prompt_estimate = 10
    call.admission = Admission(estimate=50, key=key)
    call.slot = state.usage.reserve()
    return call


def queued_rows(call: Call) -> list:
    """The rows queued so far; also checks the call no longer holds a queue slot."""
    writer = call.state.usage
    assert writer.reserved == 0
    return [writer.queue.get_nowait() for _ in range(writer.queue.qsize())]


async def test_response_dropped_before_the_generator_runs_still_settles_and_closes():
    call = a_call()
    call.result.provider = "mock"
    stack = FakeStack()
    opened = OpenStream(stack, None, "first")

    async def never_started():
        yield b"x"

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        await asyncio.Event().wait()

    call.opened = opened
    call.relay = never_started()
    await StreamingResponse(call.relay)({"type": "http"}, receive, send)
    await call.close()

    assert stack.closed == 1
    assert [row.status for row in queued_rows(call)] == ["client_cancelled"]
    await asyncio.wait(call.state.background)
    assert call.state.limiter.settled == [50]  # the whole reservation, as for a non-stream


async def test_finish_is_safe_to_await_twice_and_writes_one_row():
    call = a_call()
    first = call.finish()
    assert call.finish() is first
    await first
    await call.finish()
    assert len(queued_rows(call)) == 1


class BrokenStack:
    async def aclose(self):
        raise RuntimeError("socket already gone")


async def test_close_still_writes_the_row_when_closing_the_upstream_fails():
    call = a_call()
    call.result.provider = "mock"
    with pytest.raises(RuntimeError):
        call.opened = OpenStream(BrokenStack(), None, "first")
        await call.close()
    assert [row.status for row in queued_rows(call)] == ["client_cancelled"]


async def test_send_failing_before_the_stream_starts_still_finishes_the_call():
    call = a_call()
    call.result.provider = "mock"
    stack = FakeStack()

    async def never_started():
        yield b"x"

    async def receive():
        await asyncio.Event().wait()

    async def send(message):
        raise OSError("connection reset")

    call.opened = OpenStream(stack, None, "first")
    call.relay = never_started()
    with pytest.raises(OSError):
        await StreamingResponse(call.relay)({"type": "http"}, receive, send)
    await call.close()
    assert stack.closed == 1
    assert [row.status for row in queued_rows(call)] == ["client_cancelled"]


async def test_client_leaving_mid_stream_is_charged_for_what_was_streamed():
    call = a_call()
    call.result.provider = "mock"
    closed = []
    stack = AsyncExitStack()
    stack.callback(closed.append, True)

    async def no_more_events():
        await asyncio.Event().wait()
        yield ""

    first = json.dumps({"choices": [{"delta": {"content": "hello"}}]})
    opened = OpenStream(stack, no_more_events(), first)
    stream = proxy.relay_stream(opened, call.result, 30, None)
    call.opened = opened
    call.relay = stream
    bodies = []

    async def receive():
        while len(bodies) < 1:
            await asyncio.sleep(0)
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body":
            bodies.append(message)
            await asyncio.Event().wait()

    await StreamingResponse(stream)({"type": "http"}, receive, send)
    await call.close()
    assert closed == [True]
    row = queued_rows(call)[0]
    assert row.status == "client_cancelled"
    assert row.completion_tokens == 2  # "hello", not the 40 tokens reserved for the answer


async def test_close_does_nothing_more_once_the_call_finished():
    call = a_call()
    call.result.status = "ok"
    await call.finish()
    await call.close()
    await call.close()
    assert [row.status for row in queued_rows(call)] == ["ok"]


async def test_close_after_release_writes_no_row():
    call = a_call()
    call.slot.release()
    await call.close()
    assert queued_rows(call) == []
    assert call.settled is None


async def test_close_before_admission_gives_the_slot_back_without_a_row():
    call = a_call()
    call.admission = None
    await call.close()
    assert queued_rows(call) == []
    assert call.settled is None


async def test_close_still_closes_the_upstream_when_closing_the_relay_fails():
    call = a_call()
    stack = FakeStack()
    call.opened = OpenStream(stack, None, "first")

    async def broken_relay():
        try:
            yield b"x"
        finally:
            raise RuntimeError("relay broke while closing")

    call.relay = broken_relay()
    await anext(call.relay)
    with pytest.raises(RuntimeError):
        await call.close()
    assert stack.closed == 1
    assert [row.status for row in queued_rows(call)] == ["client_cancelled"]


async def test_cancelled_after_the_reply_was_built_still_releases_everything():
    call = a_call()
    call.result.provider = "mock"
    stack = FakeStack()

    async def never_started():
        yield b"x"

    async def app(scope, receive, send):
        call.opened = OpenStream(stack, None, "first")
        call.relay = never_started()
        register_cleanup(scope, call.close)
        raise asyncio.CancelledError

    middleware = RequestContextMiddleware(app, 1000)
    scope = {"type": "http", "headers": []}
    with pytest.raises(asyncio.CancelledError):
        await middleware(scope, None, None)

    assert stack.closed == 1
    assert call.slot.held is False
    assert [row.status for row in queued_rows(call)] == ["client_cancelled"]
    await asyncio.wait(call.state.background)
    assert call.state.limiter.settled == [50]


async def test_a_failing_cleanup_does_not_stop_the_next_one():
    ran = []

    async def broken():
        raise RuntimeError("boom")

    async def fine():
        ran.append(True)

    async def app(scope, receive, send):
        register_cleanup(scope, broken)
        register_cleanup(scope, fine)

    await RequestContextMiddleware(app, 1000)({"type": "http", "headers": []}, None, None)
    assert ran == [True]


async def test_unexpected_error_in_the_stream_is_not_recorded_as_ok():
    call = a_call()
    call.result.provider = "mock"

    async def broken_events():
        raise RuntimeError("parser bug")
        yield ""

    first = json.dumps({"choices": [{"delta": {"content": "hello"}}]})
    opened = OpenStream(AsyncExitStack(), broken_events(), first)
    stream = proxy.relay_stream(opened, call.result, 30, None)
    with pytest.raises(RuntimeError):
        async for _ in stream:
            pass
    assert call.result.status == "stream_error"


async def test_finished_stream_is_recorded_as_ok():
    call = a_call()

    async def events():
        yield "[DONE]"

    opened = OpenStream(AsyncExitStack(), events(), json.dumps({"choices": []}))
    stream = proxy.relay_stream(opened, call.result, 30, SimpleNamespace(succeeded=lambda *_: None))
    async for _ in stream:
        pass
    assert call.result.status == "ok"


async def test_close_gives_the_slot_back_when_the_admit_task_was_cancelled():
    call = a_call()
    call.admission = None
    call.admitting = asyncio.create_task(asyncio.Event().wait())
    await asyncio.sleep(0)
    call.admitting.cancel()
    await call.close()
    assert queued_rows(call) == []
    assert call.slot.held is False


async def test_close_gives_the_slot_back_when_close_itself_is_cancelled_during_admit():
    call = a_call()
    call.admission = None
    call.admitting = asyncio.create_task(asyncio.Event().wait())
    closing = asyncio.create_task(call.close())
    await asyncio.sleep(0.01)
    closing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await closing
    assert call.slot.held is False
    call.admitting.cancel()
