from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from clients.redis import redis_lifespan
from fastapi import FastAPI
from routers.moderation import router as moderation_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
    async with redis_lifespan():
        yield


app = FastAPI(lifespan=lifespan)


@app.get('/')
async def root():
    return {'message': 'Hello World'}


app.include_router(moderation_router)
