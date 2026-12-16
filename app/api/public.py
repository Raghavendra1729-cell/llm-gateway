"""Open, read-only numbers for the public page: no auth, no writes, cached for a few seconds."""

import logging
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request

from app.api.deps import client_address
from app.clients.db import DB_ERRORS
from app.errors import GatewayError
from app.repositories import public_stats
from app.services import demo

# Seconds an answer is kept. The VM is small, so the page costs a query per endpoint per TTL.
STATS_TTL_S = 20
REQUESTS_TTL_S = 10

router = APIRouter(prefix="/public")
log = logging.getLogger(__name__)


async def cached(
    request: Request, key: str, load: Callable[[], Awaitable[Any]], ttl_s: float
) -> Any:
    try:
        return await request.app.state.public_cache.get(key, load, ttl_s)
    except DB_ERRORS as exc:
        log.warning("public stats unavailable", extra={"reason": type(exc).__name__})
        raise GatewayError(
            503, "stats_unavailable", "the numbers cannot be read right now"
        ) from exc


@router.get("/summary")
async def summary(request: Request) -> dict:
    db = request.app.state.db
    body = await cached(request, "summary", lambda: public_stats.summary(db), STATS_TTL_S)
    return {"version": request.app.state.settings.git_sha, **body}


@router.get("/timeseries")
async def timeseries(request: Request, range: str = "24h") -> dict:
    if range not in public_stats.RANGES:
        raise GatewayError(422, "invalid_request", "range must be 24h or 7d")
    db = request.app.state.db
    return await cached(
        request,
        f"timeseries:{range}",
        lambda: public_stats.timeseries(db, range),
        STATS_TTL_S,
    )


@router.get("/providers")
async def providers(request: Request) -> dict:
    db = request.app.state.db
    seen = await cached(
        request, "providers", lambda: public_stats.provider_activity(db), STATS_TTL_S
    )
    status = request.app.state.provider_status
    out = []
    for name in request.app.state.providers.providers:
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
    limit: Annotated[int, Query(ge=1, le=50)] = 25,
    cursor: Annotated[int | None, Query(ge=0)] = None,
) -> dict:
    db = request.app.state.db
    return await cached(
        request,
        f"requests:{limit}:{cursor}",
        lambda: public_stats.recent_requests(db, limit, cursor),
        REQUESTS_TTL_S,
    )


@router.post("/demo")
async def run_demo(request: Request) -> dict:
    """Sends a few short test requests through the gateway so the page shows traffic."""
    state = request.app.state
    if not state.settings.demo_key:
        raise GatewayError(503, "demo_disabled", "the demo is switched off")
    await demo.take_run(state.redis, client_address(request))
    return await demo.run(
        state.http,
        state.settings.demo_base_url.rstrip("/"),
        state.settings.demo_key,
        next(iter(state.providers.aliases)),
    )
