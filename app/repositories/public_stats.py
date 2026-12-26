"""Read-only numbers for the public page.

Every query names its columns. Nothing here returns request ids, client request ids, key
names, prefixes or hashes, IP addresses, prompts, answers or provider event details.

Only rows of the demo key (the one in DEMO_KEY, found by its hash) are ever counted or listed.
Its id is passed in as `demo_id`; with no such key it is None and every number is zero.
"""

import re
from datetime import UTC, datetime, timedelta

import asyncpg

from app.repositories import refusals
from app.services.auth import hash_key
from app.services.demo import LABELS

WINDOW_HOURS = 24
EVENT_LIMIT = 30
TOP_MODELS = 8
# Paging back stops at the newest rows, so no reader can walk the whole table.
HISTORY_ROWS = 500
# The simulated providers; only these and their events are shown.
SIM_PROVIDERS = ["sim-a", "sim-b"]
DEMO_APP = re.compile(r"demo-[0-9a-f]{16}-\d+-([a-z-]+)")


def app_label(client_request_id: str | None) -> str | None:
    """The app named in a demo request id, only if it is one of the known labels."""
    found = DEMO_APP.fullmatch(client_request_id or "")
    return found.group(1) if found and found.group(1) in LABELS else None


# The chart covers the newest run: 24 slots of 5 seconds, a run takes about 25 seconds.
BUCKET_S = 5
BUCKETS = 24


def only(column: str, param: str) -> str:
    """SQL condition that keeps the demo key's rows; `param` holds its id (null matches nothing)."""
    return f"{column} = {param}::uuid"


async def demo_key_id(pool: asyncpg.Pool, demo_key: str) -> str | None:
    """The id of the key in DEMO_KEY, found by its hash, so another key named demo never counts."""
    if not demo_key:
        return None
    value = await pool.fetchval("select id from api_keys where key_hash = $1", hash_key(demo_key))
    return str(value) if value else None


async def key_limits(pool: asyncpg.Pool, demo_id: str | None) -> dict | None:
    """The demo key's limits and nothing else about it."""
    row = await pool.fetchrow(
        "select rpm_limit as rpm, tpm_limit as tpm, daily_tokens, user_rpm_limit as user_rpm"
        f" from api_keys where {only('id', '$1')}",
        demo_id,
    )
    return dict(row) if row else None


async def request_timing(
    pool: asyncpg.Pool, demo_id: str, client_request_id: str
) -> dict[str, int] | None:
    """How one recorded demo request's time splits. None without a row or a provider."""
    row = await pool.fetchrow(
        "select gateway_ms, greatest(total_ms - gateway_ms, 0) as provider_ms from usage_records"
        f" where client_request_id = $1 and provider is not null and {only('key_id', '$2')}",
        client_request_id,
        demo_id,
    )
    return dict(row) if row else None


async def delete_demo_rows(pool: asyncpg.Pool, demo_id: str, run_id: str) -> None:
    """Deletes one demo run's usage rows. Only rows of the demo key can match."""
    await pool.execute(
        "delete from usage_records where key_id = $1::uuid and client_request_id like $2",
        demo_id,
        f"demo-{run_id}-%",
    )


async def expire_demo_rows(pool: asyncpg.Pool, demo_id: str, minutes: int) -> None:
    """Deletes demo usage rows and refused-request counters older than `minutes`."""
    age = timedelta(minutes=minutes)
    cutoff = datetime.now(UTC) - age
    await pool.execute(
        "delete from usage_records where key_id = $1::uuid and created_at < $2", demo_id, cutoff
    )
    await pool.execute(
        "delete from refused_requests where key_id = $1::uuid and minute < $2", demo_id, cutoff
    )


async def summary(pool: asyncpg.Pool, demo_id: str | None) -> dict:
    since = datetime.now(UTC) - timedelta(hours=WINDOW_HOURS)
    scope = only("key_id", "$2")
    async with pool.acquire() as conn:
        total = await conn.fetchrow(
            "select count(*) as requests,"
            " coalesce(sum(prompt_tokens + completion_tokens), 0)::bigint as tokens,"
            " min(created_at) as first_request_at from usage_records"
            f" where {only('key_id', '$1')}",
            demo_id,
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
            f" from usage_records where created_at >= $1 and {scope}",
            since,
            demo_id,
        )
        by_status = await conn.fetch(
            "select status, count(*) as count from usage_records"
            f" where created_at >= $1 and {scope} group by status",
            since,
            demo_id,
        )
        by_provider = await conn.fetch(
            "select coalesce(provider, 'none') as provider, count(*) as count"
            f" from usage_records where created_at >= $1 and {scope} group by 1",
            since,
            demo_id,
        )
        by_model = await conn.fetch(
            "select model, sum(prompt_tokens)::bigint as prompt_tokens,"
            " sum(completion_tokens)::bigint as completion_tokens from usage_records"
            f" where created_at >= $1 and model is not null and {scope} group by model"
            " order by sum(prompt_tokens + completion_tokens) desc, model limit $3",
            since,
            demo_id,
            TOP_MODELS,
        )
        refused_rows = await conn.fetch(
            "select status, sum(count)::int as count from refused_requests"
            f" where minute >= $1 and {only('key_id', '$2')} group by status",
            since,
            demo_id,
        )
    found = {row["status"]: row["count"] for row in refused_rows}
    refused = {status: found.get(status, 0) for status in refusals.STATUSES}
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
            "tokens_by_model": [dict(row) for row in by_model],
        },
        "refused": refused,
        "refused_total": sum(refused.values()),
    }


async def timeseries(pool: asyncpg.Pool, demo_id: str | None) -> dict:
    """The last two minutes while requests arrive. It stops 30 seconds after the newest request, so
    a finished run stays on the chart until its rows expire."""
    rows = await pool.fetch(
        f"""
        with newest as (
            select least(now(), max(created_at) + interval '30 seconds') as at
            from usage_records where {only("key_id", "$1")}
        ),
        slots as (
            select date_bin($2, coalesce(at, now()), 'epoch') - $2 * back as t
            from newest, generate_series(0, $3 - 1) as back
        ),
        used as (
            select date_bin($2, created_at, 'epoch') as t,
                   count(*) as requests,
                   count(*) filter (where status <> 'ok') as errors,
                   percentile_disc(0.5) within group (order by total_ms) as p50_ms,
                   percentile_disc(0.95) within group (order by total_ms) as p95_ms
            from usage_records
            where created_at >= (select min(t) from slots) and {only("key_id", "$1")}
            group by 1
        )
        select t, coalesce(requests, 0) as requests, coalesce(errors, 0) as errors, p50_ms, p95_ms
        from slots left join used using (t)
        order by t
        """,
        demo_id,
        timedelta(seconds=BUCKET_S),
        BUCKETS,
    )
    return {"bucket_s": BUCKET_S, "points": [dict(row) for row in rows]}


async def provider_activity(pool: asyncpg.Pool, demo_id: str | None) -> dict:
    since = datetime.now(UTC) - timedelta(hours=WINDOW_HOURS)
    rows = await pool.fetch(
        "select provider, count(*) as requests,"
        " count(*) filter (where status <> 'ok') as errors,"
        " percentile_disc(0.5) within group (order by total_ms) as p50_ms"
        " from usage_records where created_at >= $1 and provider is not null"
        f" and {only('key_id', '$2')} group by provider",
        since,
        demo_id,
    )
    events = await pool.fetch(
        "select provider, event, created_at from provider_events where provider = any($1)"
        " order by id desc limit $2",
        SIM_PROVIDERS,
        EVENT_LIMIT,
    )
    return {
        "activity": {row["provider"]: dict(row) for row in rows},
        "events": [dict(row) for row in events],
    }


async def recent_requests(
    pool: asyncpg.Pool, limit: int, cursor: int | None, demo_id: str | None
) -> dict:
    rows = await pool.fetch(
        "select u.id, u.created_at, u.alias, u.provider, u.client_request_id,"
        " u.model, u.status, u.prompt_tokens, u.completion_tokens, u.tokens_estimated,"
        " u.failovers, u.ttft_ms, u.total_ms, u.gateway_ms"
        " from usage_records u"
        " where ($1::bigint is null or u.id < $1)"
        " and u.id >= coalesce((select id from usage_records where"
        f" {only('key_id', '$4')} order by id desc offset $3 - 1 limit 1), 0)"
        f" and {only('u.key_id', '$4')}"
        " order by u.id desc limit $2",
        cursor,
        limit + 1,
        HISTORY_ROWS,
        demo_id,
    )
    page = rows[:limit]
    data = []
    for row in page:
        item = dict(row)
        item["app"] = app_label(item.pop("client_request_id"))
        data.append({**item, "key": "demo"})
    return {"data": data, "next_cursor": page[-1]["id"] if len(rows) > limit else None}
