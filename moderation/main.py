import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from clients.postgres import get_pg_connection, postgres_lifespan
from clients.redis import get_redis_client, redis_lifespan
from fastapi import FastAPI, status
from fastapi.responses import JSONResponse, Response
from observability.logging import configure_json_logging
from observability.middleware import PrometheusMiddleware, TraceIdMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from routers.moderation import router as moderation_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
    configure_json_logging('api')
    async with postgres_lifespan(), redis_lifespan():
        yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(PrometheusMiddleware)
app.add_middleware(TraceIdMiddleware)


@app.get('/')
async def root():
    return {'message': 'Hello World'}


@app.get('/metrics', include_in_schema=False)
async def metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get('/health/live', include_in_schema=False)
async def health_live() -> dict[str, str]:
    return {'status': 'ok'}


@app.get('/health/ready', include_in_schema=False)
async def health_ready() -> JSONResponse:
    unavailable: list[str] = []

    try:
        async with asyncio.timeout(1.0), get_pg_connection() as connection:
            await connection.execute('SELECT 1')
    except Exception:  # noqa: BLE001
        unavailable.append('postgres')

    try:
        async with asyncio.timeout(0.5):
            await get_redis_client().ping()
    except Exception:  # noqa: BLE001
        unavailable.append('redis')

    if 'postgres' in unavailable:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={'status': 'unready', 'unavailable': unavailable},
        )
    if 'redis' in unavailable:
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={'status': 'degraded', 'unavailable': unavailable},
        )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={'status': 'ok', 'unavailable': []},
    )


app.include_router(moderation_router)
