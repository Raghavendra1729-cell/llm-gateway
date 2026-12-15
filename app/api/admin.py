from datetime import UTC, date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import require_admin
from app.errors import GatewayError
from app.repositories import keys, provider_events
from app.repositories import refusals as refusals_repo
from app.repositories import usage as usage_repo
from app.schemas.admin import KeyCreate, KeyCreated, KeyOut, KeyPatch
from app.services import auth

router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])


def key_out(row, used: int | None = None) -> dict:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "key_prefix": row["key_prefix"],
        "rpm_limit": row["rpm_limit"],
        "tpm_limit": row["tpm_limit"],
        "daily_tokens": row["daily_tokens"],
        "user_rpm_limit": row["user_rpm_limit"],
        "active": row["active"],
        "created_at": row["created_at"],
        "tokens_used_today": used,
    }


async def forget_cached_key(request: Request, row) -> dict:
    if row is None:
        raise GatewayError(404, "invalid_request", "key not found")
    settings = request.app.state.settings
    await auth.invalidate(
        request.app.state.redis,
        row["key_hash"],
        row["active"],
        settings.key_cache_ttl_s,
        request.app.state.key_cache_secret,
    )
    return key_out(row)


@router.post("/keys", status_code=201, response_model=KeyCreated)
async def create_key(request: Request, body: KeyCreate) -> dict:
    key, key_hash, prefix = auth.new_key()
    row = await keys.create(
        request.app.state.db,
        body.name,
        key_hash,
        prefix,
        body.rpm_limit,
        body.tpm_limit,
        body.daily_tokens,
        body.user_rpm_limit,
    )
    return {**key_out(row), "key": key}


@router.get("/keys", response_model=list[KeyOut])
async def list_keys(request: Request) -> list[dict]:
    rows = await keys.list_all(request.app.state.db)
    used = await request.app.state.limiter.used_today([str(r["id"]) for r in rows])
    return [key_out(r, used[str(r["id"])]) for r in rows]


@router.patch("/keys/{key_id}", response_model=KeyOut)
async def patch_key(request: Request, key_id: UUID, body: KeyPatch) -> dict:
    row = await keys.update(request.app.state.db, str(key_id), body.model_dump(exclude_unset=True))
    return await forget_cached_key(request, row)


@router.get("/usage/summary")
async def usage_summary(request: Request, day: date | None = None) -> dict:
    day = day or datetime.now(UTC).date()
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    db = request.app.state.db
    return {
        "day": day.isoformat(),
        **await usage_repo.summary(db, start),
        "per_minute": await usage_repo.per_minute(db),
        "refused": await refusals_repo.totals(db, start),
        "refused_per_minute": await refusals_repo.per_minute(db),
    }


@router.get("/refusals")
async def list_refusals(
    request: Request,
    key_id: UUID | None = None,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict:
    rows = await refusals_repo.find(
        request.app.state.db, str(key_id) if key_id else None, status, limit
    )
    return {"data": rows}


@router.get("/requests")
async def list_requests(
    request: Request,
    key_id: UUID | None = None,
    provider: str | None = None,
    status: str | None = None,
    failovers_gt0: bool = False,
    client_request_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: int | None = None,
) -> dict:
    rows = await usage_repo.find_requests(
        request.app.state.db,
        key_id=str(key_id) if key_id else None,
        provider=provider,
        status=status,
        failovers_gt0=failovers_gt0,
        client_request_id=client_request_id,
        cursor=cursor,
        limit=limit + 1,
    )
    page = rows[:limit]
    return {"data": page, "next_cursor": page[-1]["id"] if len(rows) > limit else None}


@router.get("/requests/{request_id}")
async def get_request(request: Request, request_id: str) -> dict:
    row = await usage_repo.get_request(request.app.state.db, request_id)
    if row is None:
        raise GatewayError(404, "invalid_request", "request not found")
    return row


async def provider_out(request: Request, name: str) -> dict:
    status = request.app.state.provider_status
    events = await provider_events.recent(request.app.state.db, name)
    return {**status.snapshot(name), "events": events}


def known_provider(request: Request, name: str) -> None:
    if name not in request.app.state.providers.providers:
        raise GatewayError(404, "invalid_request", "provider not found")


@router.get("/providers")
async def list_providers(request: Request) -> list[dict]:
    return [await provider_out(request, name) for name in request.app.state.providers.providers]


@router.post("/providers/{name}/disable")
async def disable_provider(request: Request, name: str) -> dict:
    known_provider(request, name)
    request.app.state.provider_status.set_enabled(name, False)
    return await provider_out(request, name)


@router.post("/providers/{name}/enable")
async def enable_provider(request: Request, name: str) -> dict:
    known_provider(request, name)
    request.app.state.provider_status.set_enabled(name, True)
    return await provider_out(request, name)
