from datetime import datetime, timedelta

import asyncpg

STATUSES = (
    "rate_limited",
    "user_rate_limited",
    "budget_exceeded",
    "limiter_unavailable",
    "usage_backlog_full",
)


async def add(pool: asyncpg.Pool, counts: dict[tuple[datetime, str, str], int]) -> None:
    minutes, key_ids, statuses = zip(*counts, strict=True)
    await pool.execute(
        "insert into refused_requests (minute, key_id, status, count)"
        " select * from unnest($1::timestamptz[], $2::uuid[], $3::text[], $4::int[])"
        " on conflict (minute, key_id, status)"
        " do update set count = refused_requests.count + excluded.count",
        list(minutes),
        list(key_ids),
        list(statuses),
        list(counts.values()),
    )


async def totals(pool: asyncpg.Pool, start: datetime) -> dict[str, int]:
    rows = await pool.fetch(
        "select status, sum(count)::int as count from refused_requests"
        " where minute >= $1 and minute < $2 group by status",
        start,
        start + timedelta(days=1),
    )
    found = {row["status"]: row["count"] for row in rows}
    return {status: found.get(status, 0) for status in STATUSES}


async def per_minute(pool: asyncpg.Pool) -> list[dict]:
    rows = await pool.fetch(
        "select minute, status, sum(count)::int as count from refused_requests"
        " where minute >= now() - interval '60 minutes' group by 1, 2 order by 1, 2"
    )
    return [dict(row) for row in rows]


async def find(
    pool: asyncpg.Pool, key_id: str | None, status: str | None, limit: int
) -> list[dict]:
    rows = await pool.fetch(
        "select minute, key_id, status, count from refused_requests"
        " where ($1::uuid is null or key_id = $1::uuid) and ($2::text is null or status = $2)"
        " order by minute desc, status limit $3",
        key_id,
        status,
        limit,
    )
    return [{**dict(row), "key_id": str(row["key_id"])} for row in rows]
