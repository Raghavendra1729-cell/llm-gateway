"""Read-only numbers for the public page.

Every query names its columns. Nothing here returns request ids, client request ids, key
names, prefixes or hashes, IP addresses, prompts, answers or provider event details.
"""

from datetime import UTC, datetime, timedelta
from hashlib import sha256

import asyncpg

from app.repositories import refusals

WINDOW_HOURS = 24
EVENT_LIMIT = 30
# Paging back stops at the newest rows, so no reader can walk the whole table.
HISTORY_ROWS = 500

# range -> (date_trunc unit, bucket width, how many buckets)
RANGES = {
    "24h": ("hour", "1 hour", 24),
    "7d": ("day", "1 day", 7),
}


def short_key(key_id: object) -> str:
    return "key-" + sha256(str(key_id).encode()).hexdigest()[:6]


async def summary(pool: asyncpg.Pool) -> dict:
    since = datetime.now(UTC) - timedelta(hours=WINDOW_HOURS)
    async with pool.acquire() as conn:
        total = await conn.fetchrow(
            "select count(*) as requests,"
            " coalesce(sum(prompt_tokens + completion_tokens), 0)::bigint as tokens,"
            " min(created_at) as first_request_at from usage_records"
        )
        window = await conn.fetchrow(
            "select count(*) as requests,"
            " count(*) filter (where status = 'ok') as ok,"
            " coalesce(sum(prompt_tokens), 0)::bigint as prompt_tokens,"
            " coalesce(sum(completion_tokens), 0)::bigint as completion_tokens,"
            " coalesce(sum(failovers), 0)::bigint as failovers,"
            " count(*) filter (where failovers > 0) as requests_with_failover,"
            " percentile_disc(0.5) within group (order by total_ms) as p50_ms,"
            " percentile_disc(0.95) within group (order by total_ms) as p95_ms,"
            " percentile_disc(0.5) within group (order by ttft_ms) as ttft_p50_ms,"
            " percentile_disc(0.95) within group (order by ttft_ms) as ttft_p95_ms,"
            " percentile_disc(0.5) within group (order by gateway_ms) as gateway_p50_ms,"
            " percentile_disc(0.95) within group (order by gateway_ms) as gateway_p95_ms"
            " from usage_records where created_at >= $1",
            since,
        )
        by_status = await conn.fetch(
            "select status, count(*) as count from usage_records where created_at >= $1"
            " group by status",
            since,
        )
        by_provider = await conn.fetch(
            "select coalesce(provider, 'none') as provider, count(*) as count"
            " from usage_records where created_at >= $1 group by 1",
            since,
        )
    refused = await refusals.totals(pool, since)
    requests = window["requests"]
    return {
        "generated_at": datetime.now(UTC),
        "window_hours": WINDOW_HOURS,
        "all_time": dict(total),
        "window": {
            **dict(window),
            "errors": requests - window["ok"],
            "success_rate": window["ok"] / requests if requests else None,
            "by_status": {row["status"]: row["count"] for row in by_status},
            "by_provider": {row["provider"]: row["count"] for row in by_provider},
        },
        "refused": refused,
        "refused_total": sum(refused.values()),
    }


async def timeseries(pool: asyncpg.Pool, range_: str) -> dict:
    unit, width, count = RANGES[range_]
    # unit, width and count come from RANGES above, never from the request.
    rows = await pool.fetch(
        f"""
        with buckets as (
            select generate_series(
                date_trunc('{unit}', now(), 'UTC') - interval '{width}' * {count - 1},
                date_trunc('{unit}', now(), 'UTC'),
                interval '{width}'
            ) as t
        ),
        used as (
            select date_trunc('{unit}', created_at, 'UTC') as t,
                   count(*) as requests,
                   count(*) filter (where status <> 'ok') as errors,
                   sum(prompt_tokens + completion_tokens)::bigint as tokens,
                   percentile_disc(0.5) within group (order by total_ms) as p50_ms,
                   percentile_disc(0.95) within group (order by total_ms) as p95_ms
            from usage_records
            where created_at >= (select min(t) from buckets)
            group by 1
        ),
        refused as (
            select date_trunc('{unit}', minute, 'UTC') as t, sum(count)::bigint as refused
            from refused_requests
            where minute >= (select min(t) from buckets)
            group by 1
        )
        select b.t, coalesce(u.requests, 0) as requests, coalesce(u.errors, 0) as errors,
               coalesce(u.tokens, 0) as tokens, u.p50_ms, u.p95_ms,
               coalesce(r.refused, 0) as refused
        from buckets b
        left join used u on u.t = b.t
        left join refused r on r.t = b.t
        order by b.t
        """
    )
    return {
        "range": range_,
        "bucket": unit,
        "points": [dict(row) for row in rows],
    }


async def provider_activity(pool: asyncpg.Pool) -> dict:
    since = datetime.now(UTC) - timedelta(hours=WINDOW_HOURS)
    rows = await pool.fetch(
        "select provider, count(*) as requests,"
        " count(*) filter (where status <> 'ok') as errors,"
        " percentile_disc(0.5) within group (order by total_ms) as p50_ms"
        " from usage_records where created_at >= $1 and provider is not null group by provider",
        since,
    )
    events = await pool.fetch(
        "select provider, event, created_at from provider_events order by id desc limit $1",
        EVENT_LIMIT,
    )
    return {
        "activity": {row["provider"]: dict(row) for row in rows},
        "events": [dict(row) for row in events],
    }


async def recent_requests(pool: asyncpg.Pool, limit: int, cursor: int | None) -> dict:
    # api_keys is joined only to tell the key named "demo" apart; the name is never returned.
    rows = await pool.fetch(
        "select u.id, u.created_at, u.key_id, (k.name = 'demo') as is_demo, u.alias, u.provider,"
        " u.model, u.status, u.prompt_tokens, u.completion_tokens, u.tokens_estimated,"
        " u.failovers, u.ttft_ms, u.total_ms, u.gateway_ms"
        " from usage_records u join api_keys k on k.id = u.key_id"
        " where ($1::bigint is null or u.id < $1)"
        " and u.id >= coalesce((select id from usage_records order by id desc"
        " offset $3 - 1 limit 1), 0)"
        " order by u.id desc limit $2",
        cursor,
        limit + 1,
        HISTORY_ROWS,
    )
    page = rows[:limit]
    data = []
    for row in page:
        item = dict(row)
        key_id, is_demo = item.pop("key_id"), item.pop("is_demo")
        item["key"] = "demo" if is_demo else short_key(key_id)
        data.append(item)
    return {"data": data, "next_cursor": page[-1]["id"] if len(rows) > limit else None}
