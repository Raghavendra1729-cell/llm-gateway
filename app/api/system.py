import asyncio
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST

from app.api.deps import same_secret
from app.errors import GatewayError
from app.services.auth import bearer_token

router = APIRouter()
log = logging.getLogger(__name__)
CHECK_TIMEOUT_S = 2


async def check_postgres(request: Request) -> None:
    async with request.app.state.db.acquire() as conn:
        await conn.fetchval("select 1")


@router.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
async def root() -> RedirectResponse:
    return RedirectResponse("/dashboard/", status_code=307)


@router.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@router.get("/ready")
async def ready(request: Request) -> JSONResponse:
    checks = {"redis": request.app.state.redis.ping(), "postgres": check_postgres(request)}
    failed = []
    for name, check in checks.items():
        try:
            await asyncio.wait_for(check, CHECK_TIMEOUT_S)
        except Exception as exc:
            log.warning("readiness check failed", extra={"check": name, "reason": repr(exc)})
            failed.append(name)
    if failed:
        return JSONResponse({"status": "unavailable", "failed": failed}, status_code=503)
    return JSONResponse({"status": "ready"})


@router.get("/v1/status")
async def provider_states(request: Request) -> dict:
    status = request.app.state.provider_status
    return {
        "version": request.app.state.settings.git_sha,
        "providers": [
            {
                "name": name,
                "healthy": status.usable(name),
                "state": status.public_state(name),
                "last_seen": status.health[name].last_seen,
            }
            for name in request.app.state.providers.providers
        ],
    }


@router.get("/metrics")
async def metrics(request: Request) -> Response:
    settings = request.app.state.settings
    token = settings.metrics_token
    if token:
        sent = bearer_token(request.headers.get("authorization")) or ""
        if not same_secret(sent, token):
            raise GatewayError(401, "invalid_api_key", "metrics token required")
    request.app.state.metrics.set_build_info(settings.git_sha)
    return Response(request.app.state.metrics.render(), media_type=CONTENT_TYPE_LATEST)
