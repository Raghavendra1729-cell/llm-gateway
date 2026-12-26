"""Open, read-only numbers for the public page: no auth, cached for a few seconds.

The page is a working example. Every number comes from the key in DEMO_KEY, whose requests are
served by a simulated provider, so real traffic is never shown here. POST /public/demo and
POST /public/try send those requests; their rows expire after 30 minutes.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

import asyncpg
from fastapi import APIRouter, Query, Request

from app.api.deps import client_address
from app.clients.db import DB_ERRORS
from app.errors import GatewayError
from app.repositories import public_stats
from app.schemas.public import DemoBody, TryBody
from app.services import demo
from app.services.ttl_cache import TTLCache

# Seconds an answer is kept. The VM is small, so the page costs a query per endpoint per TTL.
STATS_TTL_S = 20
REQUESTS_TTL_S = 10
DEFAULT_REQUESTS_LIMIT = 25
# While a demo run is going, the page polls fast, so answers are kept for only this long.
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


async def query_public(load: Callable[[], Awaitable[Any]]) -> Any:
    try:
        return await load()
    except DB_ERRORS as exc:
        log.warning("public stats unavailable", extra={"reason": type(exc).__name__})
        raise GatewayError(
            503, "stats_unavailable", "the numbers cannot be read right now"
        ) from exc


async def cached(
    request: Request, key: str, load: Callable[[], Awaitable[Any]], ttl_s: float
) -> Any:
    if demo.live() and ttl_s < DEMO_KEY_TTL_S:
        ttl_s = min(ttl_s, LIVE_TTL_S)
    return await query_public(lambda: request.app.state.public_cache.get(key, load, ttl_s))


async def demo_id(request: Request) -> str | None:
    db = request.app.state.db
    return await cached(
        request,
        "demo_key_id",
        lambda: public_stats.demo_key_id(db, request.app.state.settings.demo_key),
        DEMO_KEY_TTL_S,
    )


async def expire_demo_rows(request: Request, key_id: str | None) -> None:
    """Deletes demo rows older than 30 minutes, at most once a minute."""
    if key_id is None:
        return
    db = request.app.state.db

    async def load() -> bool:
        await public_stats.expire_demo_rows(db, key_id, DEMO_EXPIRY_MINUTES)
        return True

    await cached(request, "demo_expire", load, DEMO_CLEANUP_EVERY_S)


@router.get("/summary")
async def summary(request: Request) -> dict:
    db = request.app.state.db
    key_id = await demo_id(request)

    async def load() -> dict:
        await expire_demo_rows(request, key_id)
        return {
            **await public_stats.summary(db, key_id),
            "limits": await public_stats.key_limits(db, key_id),
            "try_limits": {
                "per_address_rpm": TRIES_PER_ADDRESS,
                "all_visitors_rpm": demo.TRIES_PER_MINUTE,
            },
        }

    return await cached(request, "summary", load, STATS_TTL_S)


@router.get("/timeseries")
async def timeseries(request: Request) -> dict:
    db = request.app.state.db
    key_id = await demo_id(request)
    return await cached(
        request,
        "timeseries",
        lambda: public_stats.timeseries(db, key_id),
        STATS_TTL_S,
    )


@router.get("/providers")
async def providers(request: Request) -> dict:
    db = request.app.state.db
    key_id = await demo_id(request)
    seen = await cached(
        request,
        "providers",
        lambda: public_stats.provider_activity(db, key_id),
        STATS_TTL_S,
    )
    status = request.app.state.provider_status
    out = []
    for name in public_stats.SIM_PROVIDERS:
        if name not in request.app.state.providers.providers:
            continue
        state = status.snapshot(name)
        activity = seen["activity"].get(name, {})
        out.append(
            {
                "name": name,
                "state": state["state"],
                "breaker": state["breaker"],
                "last_latency_ms": state["last_latency_ms"],
                "last_seen": state["last_seen"],
                "since": state["since"],
                "health_check": state["health_check"],
                "requests_24h": activity.get("requests", 0),
                "errors_24h": activity.get("errors", 0),
                "p50_ms_24h": activity.get("p50_ms"),
            }
        )
    return {"providers": out, "events": seen["events"]}


@router.get("/requests")
async def requests(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=50)] = DEFAULT_REQUESTS_LIMIT,
    cursor: Annotated[int | None, Query(ge=0, le=2**63 - 1)] = None,
) -> dict:
    db = request.app.state.db
    key_id = await demo_id(request)

    async def load() -> dict:
        return await public_stats.recent_requests(db, limit, cursor, key_id)

    if cursor is None and limit == DEFAULT_REQUESTS_LIMIT:
        return await cached(request, "requests", load, REQUESTS_TTL_S)
    return await query_public(load)


async def require_demo_key(request: Request) -> str:
    if not request.app.state.settings.demo_key:
        raise GatewayError(503, "demo_disabled", "the demo is switched off")
    key_id = await demo_id(request)
    if key_id is None:
        raise GatewayError(503, "demo_disabled", "DEMO_KEY is not a key in this gateway")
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
        await forget_numbers(state.public_cache)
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


async def forget_numbers(cache: TTLCache) -> None:
    """At most once per LIVE_TTL_S, so single requests cannot switch the cache off."""

    async def load() -> bool:
        demo.forget_numbers(cache)
        return True

    await cache.get("demo_forget", load, LIVE_TTL_S)


@router.post("/demo")
async def run_demo(request: Request, body: DemoBody | None = None) -> dict:
    """Starts 45 simulated requests, spread over about 25 s; the run before this one is deleted."""
    state = request.app.state
    key_id = await require_demo_key(request)
    await demo.take_run(state.redis, client_address(request))
    await expire_demo_rows(request, key_id)
    previous = body.previous_run_id if body else None
    if demo.valid_run_id(previous):
        try:
            await public_stats.delete_demo_rows(state.db, key_id, previous)
        except DB_ERRORS as exc:
            log.warning(
                "could not delete the previous demo run", extra={"reason": type(exc).__name__}
            )
    return demo.start(
        state,
        state.settings.demo_base_url.rstrip("/"),
        state.settings.demo_key,
        demo.new_run_id(),
        state.background,
    )


@router.get("/demo/{run_id}")
async def demo_progress(run_id: str) -> dict:
    """How far a run has got. Kept in this process only; no database query."""
    found = demo.progress_of(run_id)
    if found is None:
        raise GatewayError(404, "not_found", "no such demo run")
    return found
