import logging

import asyncpg

log = logging.getLogger(__name__)


async def record(pool: asyncpg.Pool, provider: str, event: str) -> None:
    try:
        await pool.execute(
            "insert into provider_events (provider, event) values ($1, $2)", provider, event
        )
    except Exception:
        log.exception("could not write provider event", extra={"provider": provider})


async def recent(pool: asyncpg.Pool, provider: str, limit: int = 20) -> list[dict]:
    rows = await pool.fetch(
        "select event, detail, created_at from provider_events where provider = $1"
        " order by id desc limit $2",
        provider,
        limit,
    )
    return [dict(row) for row in rows]
