import asyncpg

DB_ERRORS = (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError)


async def create_pool(url: str) -> asyncpg.Pool:
    return await asyncpg.create_pool(url, min_size=1, max_size=10, timeout=5, command_timeout=10)


async def close_pool(pool: asyncpg.Pool) -> None:
    await pool.close()
