from dataclasses import dataclass

import asyncpg


@dataclass
class ApiKey:
    id: str
    name: str
    key_prefix: str
    rpm_limit: int
    tpm_limit: int
    daily_tokens: int
    user_rpm_limit: int | None
    active: bool


COLUMNS = "id, name, key_prefix, rpm_limit, tpm_limit, daily_tokens, user_rpm_limit, active"
EDITABLE = {"rpm_limit", "tpm_limit", "daily_tokens", "user_rpm_limit", "active"}


def to_key(row: asyncpg.Record) -> ApiKey:
    return ApiKey(
        id=str(row["id"]),
        name=row["name"],
        key_prefix=row["key_prefix"],
        rpm_limit=row["rpm_limit"],
        tpm_limit=row["tpm_limit"],
        daily_tokens=row["daily_tokens"],
        user_rpm_limit=row["user_rpm_limit"],
        active=row["active"],
    )


async def create(
    pool: asyncpg.Pool,
    name: str,
    key_hash: str,
    key_prefix: str,
    rpm_limit: int,
    tpm_limit: int,
    daily_tokens: int,
    user_rpm_limit: int | None,
) -> asyncpg.Record:
    return await pool.fetchrow(
        "insert into api_keys (name, key_hash, key_prefix, rpm_limit, tpm_limit, daily_tokens,"
        " user_rpm_limit) values ($1, $2, $3, $4, $5, $6, $7) returning *",
        name,
        key_hash,
        key_prefix,
        rpm_limit,
        tpm_limit,
        daily_tokens,
        user_rpm_limit,
    )


async def get_by_hash(pool: asyncpg.Pool, key_hash: str) -> ApiKey | None:
    row = await pool.fetchrow(f"select {COLUMNS} from api_keys where key_hash = $1", key_hash)
    return to_key(row) if row else None


async def list_all(pool: asyncpg.Pool) -> list[asyncpg.Record]:
    return await pool.fetch("select * from api_keys order by created_at, id")


async def get(pool: asyncpg.Pool, key_id: str) -> asyncpg.Record | None:
    return await pool.fetchrow("select * from api_keys where id = $1::uuid", key_id)


async def update(pool: asyncpg.Pool, key_id: str, changes: dict) -> asyncpg.Record | None:
    names = [n for n in changes if n in EDITABLE]
    if not names:
        return await get(pool, key_id)
    sets = ", ".join(f"{name} = ${i}" for i, name in enumerate(names, start=2))
    return await pool.fetchrow(
        f"update api_keys set {sets} where id = $1::uuid returning *",
        key_id,
        *(changes[n] for n in names),
    )
