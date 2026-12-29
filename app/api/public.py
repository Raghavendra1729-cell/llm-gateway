"""The data of the public page: no auth, read-only, cached for a few seconds.

The page is a working example. Every number comes from the key in DEMO_KEY, whose requests are
served by a simulated provider, so real traffic is never shown here. POST /public/demo and
POST /public/try send those requests. Their rows go after 30 minutes, except those of the last
finished run: they stay until a newer run has finished, so the page always has something to show.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import asyncpg
from fastapi import APIRouter, Request

from app.api.deps import client_address
from app.clients.db import DB_ERRORS
from app.errors import GatewayError
from app.repositories import demo_runs, public_stats
from app.repositories.demo_runs import DemoRun
from app.schemas.public import TryBody
from app.services import demo
from app.services.breaker import HALF_OPEN, OPEN, Breaker

# Seconds an answer is kept. The VM is small, so all visitors share one query per TTL.
STATS_TTL_S = 20
# While a run is going, the page polls fast, so its requests are kept for only this long.
LIVE_TTL_S = 2
DEMO_KEY_TTL_S = 60
DEMO_EXPIRY_MINUTES = 30
DEMO_CLEANUP_EVERY_S = 60
# Single requests per minute from one address; demo.TRIES_PER_MINUTE limits all of them together.
TRIES_PER_ADDRESS = 10
# The usage row is written just after the answer, so its timing is looked for this often.
TIMING_READS = 10
TIMING_WAIT_S = 0.02

router = APIRouter(prefix="/public")
log = logging.getLogger(__name__)


async def cached(
    request: Request, name: str, load: Callable[[], Awaitable[Any]], ttl_s: float = STATS_TTL_S
) -> Any:
    try:
        return await request.app.state.public_cache.get(name, load, ttl_s)
    except DB_ERRORS as exc:
        log.warning("public stats unavailable", extra={"reason": type(exc).__name__})
        raise GatewayError(
            503, "stats_unavailable", "the numbers cannot be read right now"
        ) from exc


async def demo_id(request: Request) -> str | None:
    state = request.app.state
    return await cached(
        request,
        "demo_id",
        lambda: public_stats.demo_key_id(state.db, state.settings.demo_key),
        DEMO_KEY_TTL_S,
    )


async def clear_old_rows(request: Request, key_id: str) -> None:
    """At most once a minute: the cache remembers that it was done."""
    await cached(
        request,
        "old_rows_cleared",
        lambda: demo_runs.expire_rows(request.app.state.db, key_id, DEMO_EXPIRY_MINUTES),
        DEMO_CLEANUP_EVERY_S,
    )


def public_run(run: DemoRun, live: bool) -> dict:
    return {
        "live": live,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "total": demo.REQUESTS_PER_RUN,
        "refused_at": run.refused_at,
    }


async def shown_run(request: Request, key_id: str) -> dict | None:
    """The run on the page: the one that is going, or else the last one that finished."""
    state = request.app.state
    going = state.demo_run
    run = going or await cached(request, "last_run", lambda: demo_runs.last(state.db, key_id))
    if run is None:
        return None
    requests = await cached(
        request,
        f"run:{run.run_id}",
        lambda: public_stats.run_requests(state.db, key_id, run.run_id),
        LIVE_TTL_S if going else STATS_TTL_S,
    )
    return {**public_run(run, live=run is going), "requests": requests}


def shown_state(breaker: Breaker) -> str:
    """After its wait an open breaker lets one request try again, but it only changes when that
    request comes. The page says half open from then on, and does not stay at open for hours."""
    return HALF_OPEN if breaker.state == OPEN and breaker.allows() else breaker.state


def simulated_providers(state) -> list[dict]:
    names = [n for n in public_stats.SIM_PROVIDERS if n in state.providers.providers]
    breakers = state.provider_status.breakers
    return [{"name": n, "breaker": shown_state(breakers[n])} for n in names]


@router.get("/page")
async def page(request: Request) -> dict:
    """Everything the public page shows: the example run that is going, or else the last finished
    one, with its requests; the simulated providers; the limits. `run` is null when no run ever
    finished, `limits` when the gateway has no example key."""
    state = request.app.state
    key_id = await demo_id(request)
    run = limits = None
    if key_id is not None:
        await clear_old_rows(request, key_id)
        run = await shown_run(request, key_id)
        limits = await cached(request, "limits", lambda: public_stats.key_limits(state.db, key_id))
    return {
        "generated_at": datetime.now(UTC),
        "run": run,
        "providers": simulated_providers(state),
        "events": await cached(
            request, "events", lambda: public_stats.simulated_provider_events(state.db)
        ),
        "limits": limits,
        "try_limits": {
            "per_address_rpm": TRIES_PER_ADDRESS,
            "all_visitors_rpm": demo.TRIES_PER_MINUTE,
        },
    }


async def require_demo_key(request: Request) -> str:
    if not request.app.state.settings.demo_key:
        raise GatewayError(503, "demo_disabled", "the demo is switched off")
    key_id = await demo_id(request)
    if key_id is None:
        raise GatewayError(503, "demo_disabled", "DEMO_KEY is not a key in this gateway")
    await clear_old_rows(request, key_id)
    return key_id


@router.post("/try")
async def try_one(request: Request, body: TryBody) -> dict:
    """Sends one request through the gateway and returns the status, gateway headers and JSON a
    caller would get back. One difference: an error lists only the example models. Next to them is
    how long the gateway and the provider took, null when no provider was asked."""
    state = request.app.state
    key_id = await require_demo_key(request)
    address = f"demo:try:{client_address(request)}"
    wait = await state.limiter.attempt(address, TRIES_PER_ADDRESS, TRIES_PER_ADDRESS)
    if wait:
        raise demo.limited(f"{TRIES_PER_ADDRESS} single requests per minute, try again soon", wait)
    await demo.take_try(state.redis)
    base_url = state.settings.demo_base_url.rstrip("/")
    aliases = state.providers.aliases
    answer = await demo.try_case(state.http, base_url, state.settings.demo_key, body.case, aliases)
    timing = None
    if body.case in demo.CASES_WITH_A_ROW:
        timing = await recorded_timing(state.db, key_id, answer)
    return {**answer, **(timing or {"gateway_ms": None, "provider_ms": None})}


async def recorded_timing(db: asyncpg.Pool, key_id: str, answer: dict) -> dict[str, int] | None:
    """The timing in the usage row. The answer is worth showing without it, so this never fails."""
    if answer["status"] == 429:  # refused by a limit, which leaves no row
        return None
    request_id = answer["headers"]["x-request-id"]
    try:
        for _ in range(TIMING_READS):
            timing = await public_stats.request_timing(db, key_id, request_id)
            if timing:
                return timing
            await asyncio.sleep(TIMING_WAIT_S)
    except DB_ERRORS as exc:
        log.warning("could not read a try's timing", extra={"reason": type(exc).__name__})
    return None


@router.post("/demo")
async def run_demo(request: Request) -> dict:
    """Starts 45 example requests, spread over about 25 s, and returns the run. One run goes at a
    time: a visitor who asks while one is going gets that run, and it does not count for them."""
    state = request.app.state
    key_id = await require_demo_key(request)
    if state.demo_run is None:
        await demo.take_run(state.redis, client_address(request))
    # Another visitor's run may have started while the limits were checked.
    run = state.demo_run or demo.start(state, key_id)
    return public_run(run, live=True)
