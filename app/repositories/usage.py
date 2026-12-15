from dataclasses import astuple, dataclass
from datetime import datetime, timedelta

import asyncpg

INSERT = (
    "insert into usage_records (request_id, client_request_id, key_id, alias, provider, model,"
    " prompt_tokens, completion_tokens, tokens_estimated, status, failovers, ttft_ms,"
    " total_ms, gateway_ms) values ($1, $2, $3::uuid, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13,"
    " $14) on conflict (request_id) do nothing"
)


@dataclass
class UsageRow:
    request_id: str
    client_request_id: str
    key_id: str
    alias: str
    provider: str | None
    model: str | None
    prompt_tokens: int
    completion_tokens: int
    tokens_estimated: bool
    status: str
    failovers: int
    ttft_ms: int | None
    total_ms: int
    gateway_ms: int


async def insert_rows(pool: asyncpg.Pool, rows: list[UsageRow]) -> None:
    async with pool.acquire() as conn, conn.transaction():
        await conn.executemany(INSERT, [astuple(row) for row in rows])


async def tokens_on(pool: asyncpg.Pool, key_id: str, day_start: datetime) -> int:
    return await pool.fetchval(
        "select coalesce(sum(coalesce(prompt_tokens, 0) + coalesce(completion_tokens, 0)), 0)"
        " from usage_records where key_id = $1::uuid"
        " and created_at >= $2 and created_at < $2 + interval '1 day'",
        key_id,
        day_start,
    )


async def tokens_on_many(
    pool: asyncpg.Pool, key_ids: list[str], day_start: datetime
) -> dict[str, int]:
    rows = await pool.fetch(
        "select key_id, sum(coalesce(prompt_tokens, 0) + coalesce(completion_tokens, 0))::bigint"
        " as tokens from usage_records where key_id = any($1::uuid[])"
        " and created_at >= $2 and created_at < $2 + interval '1 day' group by key_id",
        key_ids,
        day_start,
    )
    return {str(row["key_id"]): row["tokens"] for row in rows}


async def summary(pool: asyncpg.Pool, start: datetime) -> dict:
    row = await pool.fetchrow(
        "select count(*) as requests,"
        " coalesce(sum(prompt_tokens), 0) as prompt_tokens,"
        " coalesce(sum(completion_tokens), 0) as completion_tokens,"
        " coalesce(sum(failovers), 0) as failovers"
        " from usage_records where created_at >= $1 and created_at < $2",
        start,
        start + timedelta(days=1),
    )
    return dict(row)


async def per_minute(pool: asyncpg.Pool) -> list[dict]:
    rows = await pool.fetch(
        "select date_trunc('minute', created_at) as minute, provider, count(*) as requests"
        " from usage_records where created_at >= now() - interval '60 minutes'"
        " group by 1, 2 order by 1, 2"
    )
    return [dict(row) for row in rows]


def as_dict(row: asyncpg.Record) -> dict:
    return {**dict(row), "key_id": str(row["key_id"])}


async def find_requests(
    pool: asyncpg.Pool,
    *,
    key_id: str | None,
    provider: str | None,
    status: str | None,
    failovers_gt0: bool,
    client_request_id: str | None,
    cursor: int | None,
    limit: int,
) -> list[dict]:
    conditions: list[str] = []
    args: list[object] = []

    def add(condition: str, value: object) -> None:
        args.append(value)
        conditions.append(condition.format(len(args)))

    if key_id:
        add("key_id = ${}::uuid", key_id)
    if provider:
        add("provider = ${}", provider)
    if status:
        add("status = ${}", status)
    if client_request_id:
        add("client_request_id = ${}", client_request_id)
    if cursor is not None:
        add("id < ${}", cursor)
    if failovers_gt0:
        conditions.append("failovers > 0")
    args.append(limit)
    rows = await pool.fetch(
        f"select * from usage_records where {' and '.join(conditions) or 'true'}"
        f" order by id desc limit ${len(args)}",
        *args,
    )
    return [as_dict(row) for row in rows]


async def get_request(pool: asyncpg.Pool, request_id: str) -> dict | None:
    row = await pool.fetchrow("select * from usage_records where request_id = $1", request_id)
    return as_dict(row) if row else None
