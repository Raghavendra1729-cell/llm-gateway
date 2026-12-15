import argparse
import asyncio

from app.clients.db import close_pool, create_pool
from app.config import Settings
from app.db.migrate import run_migrations
from app.repositories import keys
from app.services import auth


def positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


async def main() -> None:
    parser = argparse.ArgumentParser(description="Create a gateway key and print it once.")
    parser.add_argument("--name", required=True)
    parser.add_argument("--rpm", type=positive_int, required=True)
    parser.add_argument("--tpm", type=positive_int, required=True)
    parser.add_argument("--daily", type=positive_int, required=True)
    parser.add_argument("--user-rpm", type=positive_int, default=None)
    args = parser.parse_args()

    pool = await create_pool(Settings().database_url)
    try:
        await run_migrations(pool)
        key, key_hash, prefix = auth.new_key()
        await keys.create(
            pool, args.name, key_hash, prefix, args.rpm, args.tpm, args.daily, args.user_rpm
        )
    finally:
        await close_pool(pool)
    print(key)


if __name__ == "__main__":
    asyncio.run(main())
