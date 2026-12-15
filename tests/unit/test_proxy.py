import asyncio

import httpx
import pytest

from app.config import AliasTarget, ProviderConfig, ProvidersConfig, Target
from app.errors import GatewayError
from app.services.chat import failure_status
from app.services.metrics import Metrics
from app.services.proxy import TargetFailed, check_status, first_working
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
