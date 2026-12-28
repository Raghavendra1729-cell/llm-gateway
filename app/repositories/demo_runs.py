"""The example runs of the public page.

last_demo_runs has one row per key: its newest run that finished. The usage rows of that run stay
until a newer run has finished; every other row of the example key goes after a while.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import asyncpg


@dataclass
class DemoRun:
    run_id: str
    started_at: datetime
    finished_at: datetime | None = None
    # A refused request leaves no usage row. This is when it happened, in seconds after the start.
    refused_at: list[float] = field(default_factory=list)


def request_ids(run_id: str) -> str:
    """How the client request id of every request of this run starts."""
    return f"demo-{run_id}-"


async def last(pool: asyncpg.Pool, key_id: str) -> DemoRun | None:
    row = await pool.fetchrow(
        "select run_id, started_at, finished_at, refused_at from last_demo_runs"
        " where key_id = $1::uuid",
        key_id,
    )
    return DemoRun(**row) if row else None


async def save(pool: asyncpg.Pool, key_id: str, run: DemoRun) -> None:
    """From here on this is the key's last finished run, in place of the one before."""
    await pool.execute(
        "insert into last_demo_runs (key_id, run_id, started_at, finished_at, refused_at)"
        " values ($1::uuid, $2, $3, $4, $5) on conflict (key_id) do update set"
        " run_id = excluded.run_id, started_at = excluded.started_at,"
        " finished_at = excluded.finished_at, refused_at = excluded.refused_at",
        key_id,
        run.run_id,
        run.started_at,
        run.finished_at,
        run.refused_at,
    )


async def expire_rows(pool: asyncpg.Pool, key_id: str, minutes: int) -> None:
    """Deletes the key's usage rows and refusal counters older than `minutes`, except the usage
    rows of its last finished run."""
    cutoff = datetime.now(UTC) - timedelta(minutes=minutes)
    kept = await last(pool, key_id)
    await pool.execute(
        "delete from usage_records where key_id = $1::uuid and created_at < $2"
        " and starts_with(client_request_id, $3) is not true",
        key_id,
        cutoff,
        request_ids(kept.run_id) if kept else None,
    )
    await pool.execute(
        "delete from refused_requests where key_id = $1::uuid and minute < $2", key_id, cutoff
    )
