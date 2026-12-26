import asyncio

import httpx
import pytest

from app.config import AliasTarget, ProviderConfig, ProvidersConfig, Target
from app.errors import GatewayError
from app.services.chat import failure_status
from app.services.metrics import Metrics
from app.services.proxy import (
    TargetFailed,
    check_status,
    complete,
    first_working,
    open_stream,
    relay_stream,
)
from app.services.router import no_provider_available
from app.services.status import ProviderStatus
from app.services.usage import CallRecord


def setup() -> tuple[ProviderStatus, list[Target], list[float]]:
    names = ["a", "b", "c"]
    config = ProvidersConfig(
        providers={name: ProviderConfig(base_url=f"http://{name}") for name in names},
        aliases={"x": [AliasTarget(provider=name, model="m") for name in names]},
    )
    now = [0.0]
    status = ProviderStatus(
        config, failures=1, window_s=30, cooldown_s=5, clock=lambda: now[0], metrics=Metrics()
    )
    targets = [Target(name, config.providers[name], "m") for name in names]
    return status, targets, now


async def run(status, targets, max_tries=2) -> list[str]:
    tried: list[str] = []

    async def attempt(target: Target) -> str:
        tried.append(target.provider)
        if target.provider == "b":
            raise TargetFailed("down")
        return target.provider

    await first_working(targets, attempt, CallRecord(), max_tries, status)
    return tried


def test_target_refused_at_attempt_time_does_not_use_up_a_try():
    status, targets, now = setup()
    status.failed("a", status.breakers["a"].generation)
    now[0] = 5
    assert status.begin("a") is not None
    assert asyncio.run(run(status, targets)) == ["b", "c"]


def test_provider_disabled_after_routing_is_not_called():
    status, targets, _ = setup()
    status.set_enabled("a", False)
    assert asyncio.run(run(status, targets)) == ["b", "c"]


@pytest.mark.parametrize("code", [401, 402, 403, 404])
def test_status_that_is_our_fault_fails_over(code):
    status, targets, _ = setup()
    with pytest.raises(TargetFailed) as caught:
        check_status(targets[0], httpx.Response(code))
    assert caught.value.status == code


@pytest.mark.parametrize("code", [401, 402, 403])
def test_rejected_credentials_mark_the_provider_down_without_counting(code):
    status, targets, _ = setup()
    asyncio.run(run_failing(status, targets, code))
    assert status.state("a") == "down"
    assert status.breakers["a"].allows()


def test_404_does_not_count_against_the_breaker_or_mark_down():
    status, targets, _ = setup()
    asyncio.run(run_failing(status, targets, 404))
    assert status.state("a") == "unknown"
    assert status.breakers["a"].allows()


async def test_400_fails_over_without_counting_against_the_breaker():
    status, targets, _ = setup()
    assert await run_failing(status, targets, 400) == "b"
    assert status.breakers["a"].allows()


async def test_400_from_the_only_target_goes_to_the_caller():
    status, targets, _ = setup()

    async def attempt(target: Target) -> str:
        check_status(target, httpx.Response(422))

    with pytest.raises(GatewayError) as caught:
        await first_working(targets[:1], attempt, CallRecord(), 2, status)
    assert (caught.value.status, caught.value.code) == (422, "upstream_rejected")
    assert status.breakers["a"].allows()


async def run_failing(status, targets, code) -> str:
    async def attempt(target: Target) -> str:
        if target.provider == "a":
            check_status(target, httpx.Response(code))
        return target.provider

    return await first_working(targets, attempt, CallRecord(), 2, status)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (GatewayError(504, "upstream_timeout", "x"), "upstream_timeout"),
        (GatewayError(400, "upstream_rejected", "x"), "upstream_rejected"),
        (no_provider_available(), "no_provider_available"),
        (GatewayError(502, "upstream_error", "x"), "upstream_error"),
        (GatewayError(429, "rate_limit_exceeded", "x"), "upstream_error"),
    ],
)
def test_row_status_is_our_own_error_code_or_upstream_error(error, expected):
    assert failure_status(error) == expected


class DiesAfterRoleChunk(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
        raise httpx.ReadError("connection lost")


class Completes(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n'


async def trial_stream(body: httpx.AsyncByteStream) -> tuple[ProviderStatus, str]:
    """Runs one streaming request as the half-open trial of provider a."""
    status, targets, now = setup()
    status.failed("a", status.breakers["a"].generation)
    now[0] = 5
    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=body))
    result = CallRecord()
    async with httpx.AsyncClient(transport=transport) as client:
        opened = await open_stream(client, targets[:1], {}, "r", result, 1, status)
        assert status.breakers["a"].state == "half_open"
        assert status.begin("a") is None  # the trial is still running
        sent = [chunk async for chunk in relay_stream(opened, result, 5, status)]
    assert sent[-1] == b"data: [DONE]\n\n"
    return status, result.status


async def test_half_open_trial_that_dies_mid_stream_opens_the_breaker_again():
    status, row_status = await trial_stream(DiesAfterRoleChunk())
    assert row_status == "stream_error"
    assert status.breakers["a"].state == "open"
    assert status.begin("a") is None


async def test_half_open_trial_closes_the_breaker_only_when_the_stream_completes():
    status, row_status = await trial_stream(Completes())
    assert row_status == "ok"
    assert status.breakers["a"].state == "closed"


async def test_half_open_trial_abandoned_before_it_is_read_gives_the_trial_back():
    status, targets, now = setup()
    status.failed("a", status.breakers["a"].generation)
    now[0] = 5
    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=Completes()))
    async with httpx.AsyncClient(transport=transport) as client:
        opened = await open_stream(client, targets[:1], {}, "r", CallRecord(), 1, status)
        await opened.stack.aclose()
    assert status.breakers["a"].state == "half_open"
    assert status.begin("a") is not None


async def test_a_provider_that_drips_bytes_for_ever_still_times_out():
    """Each byte resets the read timeout of the HTTP client, so only a total time stops this."""

    async def drip(reader, writer):
        try:
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n")
            while True:
                writer.write(b" ")
                await writer.drain()
                await asyncio.sleep(0.05)
        except OSError:
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(drip, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    status, _, _ = setup()
    config = ProviderConfig(base_url=f"http://127.0.0.1:{port}", timeout_s=0.3)
    async with httpx.AsyncClient(trust_env=False) as client, asyncio.timeout(3):
        with pytest.raises(GatewayError) as caught:
            await complete(client, [Target("a", config, "m")], {}, "r", CallRecord(), 1, status)
    server.close()
    assert (caught.value.status, caught.value.code) == (504, "upstream_timeout")
    assert status.breakers["a"].state == "open"
