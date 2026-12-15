import asyncio
import logging

from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError

from app.clients.redis import DOWN, UNSURE, RedisGuard, classify, create_redis


async def error_from(url: str) -> Exception:
    client: Redis = create_redis(url)
    try:
        await client.get("x")
    except Exception as exc:
        return exc
    finally:
        await client.aclose()
    raise AssertionError("expected an error")


async def test_refused_connection_is_down():
    exc = await error_from("redis://127.0.0.1:1/0")
    assert isinstance(exc, RedisConnectionError)
    assert classify(exc) == DOWN


async def test_server_that_accepts_and_never_answers_is_unsure():
    server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        exc = await error_from(f"redis://127.0.0.1:{port}/0?socket_timeout=0.2")
    finally:
        server.close()
    assert classify(exc) == UNSURE


async def test_unknown_host_is_down():
    exc = await error_from("redis://no-such-host.invalid:6379/0")
    assert classify(exc) == DOWN


async def test_connection_closed_after_the_command_was_sent_is_unsure():
    async def close_after_reading(reader, writer):
        await reader.read(100)
        writer.close()

    server = await asyncio.start_server(close_after_reading, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        exc = await error_from(f"redis://127.0.0.1:{port}/0")
    finally:
        server.close()
    assert isinstance(exc, RedisConnectionError)
    assert classify(exc) == UNSURE


def test_other_errors_are_unsure():
    assert classify(RedisConnectionError("closed while reading")) == UNSURE
    assert classify(ResponseError("LOADING")) == UNSURE
    assert classify(TimeoutError("slow")) == UNSURE


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_guard_opens_skips_then_probes_after_the_wait(caplog):
    clock = Clock()
    guard = RedisGuard(5, clock=clock)
    caplog.set_level(logging.INFO)
    assert not guard.skip()
    guard.failure(TimeoutError("slow"))
    guard.failure(TimeoutError("slow"))
    assert guard.reason == UNSURE and guard.is_open()
    assert guard.skip() and guard.retry_in() == 5
    clock.now = 4
    assert guard.skip() and guard.retry_in() == 1
    clock.now = 5
    assert not guard.skip()  # the probe
    assert guard.skip()  # everyone else still skips while the probe is out
    guard.success()
    assert not guard.skip() and guard.reason is None
    guard.success()
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    infos = [r for r in caplog.records if r.levelno == logging.INFO]
    assert len(warnings) == 1 and warnings[0].reason == UNSURE
    assert len(infos) == 1


def test_a_failed_probe_waits_another_full_period():
    clock = Clock()
    guard = RedisGuard(5, clock=clock)
    guard.failure(TimeoutError("slow"))
    clock.now = 6
    assert not guard.skip()
    guard.failure(TimeoutError("slow"))
    assert guard.skip() and guard.retry_in() == 5


def refused_error() -> RedisConnectionError:
    try:
        raise RedisConnectionError("refused") from ConnectionRefusedError(61, "refused")
    except RedisConnectionError as exc:
        return exc


def test_a_refusal_during_a_timeout_window_does_not_turn_it_into_a_fallback():
    clock = Clock()
    guard = RedisGuard(5, clock=clock)
    guard.failure(TimeoutError("slow"))
    clock.now = 1
    assert guard.failure(refused_error()) == UNSURE
    clock.now = 6
    assert not guard.skip()  # the probe, after the window
    assert guard.failure(refused_error()) == DOWN
