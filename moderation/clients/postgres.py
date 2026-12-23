from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import asyncpg


@asynccontextmanager
async def get_pg_connection() -> AsyncGenerator[asyncpg.Connection, None]:
    # TODO: 1. При каждом обращении к БД создается новое соединение

    connection: asyncpg.Connection = await asyncpg.connect(
        user='postgres',
        password='postgres',
        database='hw',
        host='localhost',
        port=5435,
    )

    try:
        yield connection
    finally:
        await connection.close()
