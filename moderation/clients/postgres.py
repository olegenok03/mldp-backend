import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import asyncpg
import settings
from errors import DatabaseUnavailableError

_postgres_pool: asyncpg.Pool | None = None
_postgres_pool_loop: asyncio.AbstractEventLoop | None = None


@asynccontextmanager
async def postgres_lifespan() -> AsyncGenerator[None]:
    global _postgres_pool, _postgres_pool_loop

    async with asyncpg.create_pool(
        user=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        database=settings.POSTGRES_DATABASE,
        host=settings.POSTGRES_HOST,
        port=settings.POSTGRES_PORT,
        min_size=1,
        max_size=settings.PG_POOL_MAX,
    ) as pool:
        _postgres_pool = pool
        _postgres_pool_loop = asyncio.get_running_loop()
        try:
            yield
        finally:
            _postgres_pool = None
            _postgres_pool_loop = None


@asynccontextmanager
async def get_pg_connection() -> AsyncGenerator[asyncpg.Connection]:
    timeout = settings.PG_POOL_ACQUIRE_TIMEOUT_S or None

    if (
        _postgres_pool is not None
        and _postgres_pool_loop is asyncio.get_running_loop()
    ):
        try:
            async with _postgres_pool.acquire(timeout=timeout) as connection:
                yield connection
        except TimeoutError as error:
            raise DatabaseUnavailableError(
                'Не удалось получить соединение из пула PostgreSQL'
            ) from error
        return

    connection: asyncpg.Connection = await asyncpg.connect(
        user=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        database=settings.POSTGRES_DATABASE,
        host=settings.POSTGRES_HOST,
        port=settings.POSTGRES_PORT,
        timeout=timeout,
    )
    try:
        yield connection
    finally:
        await connection.close()
