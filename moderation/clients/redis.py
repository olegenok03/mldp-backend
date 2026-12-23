from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import timedelta

import settings
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

_redis_client: Redis | None = None


@asynccontextmanager
async def redis_lifespan() -> AsyncGenerator[None]:
    global _redis_client

    redis_timeout = timedelta(milliseconds=200).total_seconds()
    async with Redis(
        host=settings.REDIS_HOST,
        port=settings.REDIS_PORT,
        decode_responses=True,
        max_connections=5,
        socket_connect_timeout=redis_timeout,
        socket_timeout=redis_timeout,
        retry=Retry(NoBackoff(), retries=0),
    ) as client:
        _redis_client = client
        try:
            yield
        finally:
            _redis_client = None


def get_redis_client() -> Redis:
    if _redis_client is None:
        raise RuntimeError('Redis-клиент доступен только во время работы приложения')
    return _redis_client
