"""Read-only data for the public page.

Every query names its columns. Nothing here returns request ids, client request ids, key names,
prefixes or hashes, IP addresses, prompts, answers or provider event details.

Only rows of the demo key (the one in DEMO_KEY, found by its hash) are ever read.
"""

import asyncpg

from app.repositories.demo_runs import request_ids
from app.services.auth import hash_key

EVENT_LIMIT = 5
# The simulated providers; only these and their events are shown.
SIM_PROVIDERS = ["sim-a", "sim-b"]


async def demo_key_id(pool: asyncpg.Pool, demo_key: str) -> str | None:
    """The id of the key in DEMO_KEY, found by its hash, so another key named demo never counts."""
    if not demo_key:
        return None
    value = await pool.fetchval("select id from api_keys where key_hash = $1", hash_key(demo_key))
    return str(value) if value else None


async def key_limits(pool: asyncpg.Pool, demo_id: str) -> dict:
    """The demo key's limits and nothing else about it."""
    row = await pool.fetchrow(
        "select rpm_limit as rpm, tpm_limit as tpm, daily_tokens, user_rpm_limit as user_rpm"
        " from api_keys where id = $1::uuid",
        demo_id,
    )
    return dict(row)


async def request_timing(
    pool: asyncpg.Pool, demo_id: str, client_request_id: str
) -> dict[str, int] | None:
    """How one recorded demo request's time splits. None without a row or a provider."""
    row = await pool.fetchrow(
        "select gateway_ms, greatest(total_ms - gateway_ms, 0) as provider_ms from usage_records"
        " where client_request_id = $1 and provider is not null and key_id = $2::uuid",
        client_request_id,
        demo_id,
    )
    return dict(row) if row else None


async def run_requests(pool: asyncpg.Pool, demo_id: str, run_id: str) -> list[dict]:
    """Every request of one run that a provider was asked for, newest first."""
    prefix = request_ids(run_id)
    rows = await pool.fetch(
        "select client_request_id, created_at, alias, provider, model, status, prompt_tokens,"
        " completion_tokens, tokens_estimated, failovers, total_ms, gateway_ms"
        " from usage_records where key_id = $1::uuid and starts_with(client_request_id, $2)"
        " order by id desc",
        demo_id,
        prefix,
    )
    requests = []
    for row in rows:
        request = dict(row)
        number, _, app = request.pop("client_request_id").removeprefix(prefix).partition("-")
        requests.append({"n": int(number), "app": app, **request})
    return requests


async def simulated_provider_events(pool: asyncpg.Pool) -> list[dict]:
    rows = await pool.fetch(
        "select provider, event, created_at from provider_events where provider = any($1)"
        " order by id desc limit $2",
        SIM_PROVIDERS,
        EVENT_LIMIT,
    )
    return [dict(row) for row in rows]
