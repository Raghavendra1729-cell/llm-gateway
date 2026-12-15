import logging
from pathlib import Path

import asyncpg

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
# Any fixed number works; every gateway process uses the same one so only one migrates at a time.
MIGRATION_LOCK_ID = 727001
log = logging.getLogger(__name__)


async def run_migrations(pool: asyncpg.Pool) -> list[str]:
    applied_now = []
    async with pool.acquire() as conn:
        await conn.execute("select pg_advisory_lock($1)", MIGRATION_LOCK_ID)
        try:
            await conn.execute(
                "create table if not exists schema_migrations "
                "(name text primary key, applied_at timestamptz default now())"
            )
            done = {r["name"] for r in await conn.fetch("select name from schema_migrations")}
            for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
                if path.name in done:
                    continue
                async with conn.transaction():
                    await conn.execute(path.read_text())
                    await conn.execute(
                        "insert into schema_migrations (name) values ($1)", path.name
                    )
                applied_now.append(path.name)
                log.info("applied migration", extra={"migration": path.name})
        finally:
            await conn.execute("select pg_advisory_unlock($1)", MIGRATION_LOCK_ID)
    return applied_now
