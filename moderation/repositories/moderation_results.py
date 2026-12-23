import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from random import randint
from typing import Any

import settings
from asyncpg import Connection, ForeignKeyViolationError
from clients.postgres import get_pg_connection
from clients.redis import get_redis_client
from errors import ItemNotFoundError, ModerationResultNotFoundError
from models.moderation import ModerationResultModel
from observability.metrics import CACHE_REQUESTS_TOTAL
from redis.asyncio import Redis
from redis.exceptions import RedisError
from repositories.outbox import OutboxPostgresStorage

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModerationResultStorage:
    outbox_storage: OutboxPostgresStorage = field(default_factory=OutboxPostgresStorage)

    async def create_with_outbox(
        self,
        item_id: int,
    ) -> Mapping[str, Any]:
        moderation_results_query = """
            INSERT INTO moderation_results (item_id)
            VALUES ($1::INTEGER)
            RETURNING *
        """

        async with get_pg_connection() as connection, connection.transaction():
            try:
                row = await connection.fetchrow(moderation_results_query, item_id)
            except ForeignKeyViolationError:
                raise ItemNotFoundError from None

            if row is None:
                raise RuntimeError('Failed to create moderation_result')

            await self.outbox_storage.insert(
                connection=connection,
                topic=settings.MODERATION_TOPIC,
                key=str(item_id),
                payload={
                    'task_id': row['id'],
                    'item_id': item_id,
                    'created_at': row['created_at'].isoformat(),
                },
            )

            return dict(row)

    async def get(self, task_id: int) -> Mapping[str, Any]:
        query = """
            SELECT * FROM moderation_results
            WHERE id = $1::INTEGER
            LIMIT 1
        """
        async with get_pg_connection() as connection:
            row = await connection.fetchrow(query, task_id)

            if row is None:
                raise ModerationResultNotFoundError
            return dict(row)

    async def get_many(self) -> Sequence[Mapping[str, Any]]:
        query = """
            SELECT * FROM moderation_results
        """
        async with get_pg_connection() as connection:
            rows = await connection.fetch(query)

            return [dict(row) for row in rows]

    async def delete_by_item_id(
        self, connection: Connection, item_id: int
    ) -> list[int]:
        query = """
            DELETE FROM moderation_results
            WHERE item_id = $1::INTEGER
            RETURNING id
        """
        rows = await connection.fetch(query, item_id)
        return [int(row['id']) for row in rows]

    async def delete(self, task_id: int) -> Mapping[str, Any]:
        query = """
            DELETE FROM moderation_results
            WHERE id = $1::INTEGER
            RETURNING *
        """
        async with get_pg_connection() as connection:
            row = await connection.fetchrow(query, task_id)

            if row is None:
                raise ModerationResultNotFoundError
            return dict(row)

    async def mark_completed(
        self, connection: Connection, task_id: int, is_violation: bool
    ) -> Mapping[str, Any]:

        query = """
            UPDATE moderation_results
            SET status = 'completed',
                is_violation = $2::BOOLEAN,
                error_message = NULL,
                processed_at = now()
            WHERE id = $1::INTEGER
            RETURNING *
        """
        row = await connection.fetchrow(query, task_id, is_violation)

        if row is None:
            raise ModerationResultNotFoundError
        return dict(row)

    async def mark_failed(
        self, connection: Connection, task_id: int, error_message: str
    ) -> Mapping[str, Any]:

        query = """
            UPDATE moderation_results
            SET status = 'failed',
                error_message = $2::TEXT,
                processed_at = now()
            WHERE id = $1::INTEGER
            RETURNING *
        """
        row = await connection.fetchrow(query, task_id, error_message)

        if row is None:
            raise ModerationResultNotFoundError
        return dict(row)


@dataclass(frozen=True)
class ModerationResultRedisStorage:
    # Результаты модерации меняются часто только в статусе pending, а после
    # завершения — редко (при закрытии объявления или повторе). 15 минут снижают
    # нагрузку на БД, не удерживая устаревший статус слишком долго; jitter ±3 мин
    # предотвращает одновременное истечение большого числа ключей (cache stampede).
    MODERATION_RESULT_REDIS_TTL = timedelta(minutes=15)
    MODERATION_RESULT_REDIS_TTL_JITTER = timedelta(minutes=3)

    client: Redis = field(default_factory=get_redis_client)

    async def select(self, task_id: int) -> Mapping[str, Any] | None:
        value = await self.client.get(self._key(task_id))
        return json.loads(value) if value is not None else None

    async def insert(self, task_id: int, raw_result: Mapping[str, Any]) -> None:
        jitter_seconds = int(self.MODERATION_RESULT_REDIS_TTL_JITTER.total_seconds())
        ttl = self.MODERATION_RESULT_REDIS_TTL + timedelta(
            seconds=randint(-jitter_seconds, jitter_seconds)
        )
        await self.client.set(
            self._key(task_id),
            json.dumps(dict(raw_result), default=str),
            ex=ttl,
        )

    async def delete(self, task_id: int) -> None:
        await self.client.delete(self._key(task_id))

    @staticmethod
    def _key(task_id: int) -> str:
        return f'moderation_result.{task_id}'


@dataclass(frozen=True)
class ModerationResultRepository:
    moderation_result_storage: ModerationResultStorage = field(
        default_factory=ModerationResultStorage
    )
    redis_storage: ModerationResultRedisStorage = field(
        default_factory=ModerationResultRedisStorage
    )

    async def create_with_outbox(
        self,
        item_id: int,
    ) -> ModerationResultModel:
        raw_moderation_result = await self.moderation_result_storage.create_with_outbox(
            item_id=item_id,
        )
        return ModerationResultModel(**raw_moderation_result)

    async def get(self, task_id: int) -> ModerationResultModel:
        try:
            raw_moderation_result = await self.redis_storage.select(task_id)
            if raw_moderation_result is not None:
                CACHE_REQUESTS_TOTAL.labels(result='hit').inc()
                return ModerationResultModel(**raw_moderation_result)
            CACHE_REQUESTS_TOTAL.labels(result='miss').inc()
        except RedisError as error:
            logger.warning('Ошибка чтения кэша Redis для task_id=%s: %s', task_id, error)
            CACHE_REQUESTS_TOTAL.labels(result='error').inc()

        raw_moderation_result = await self.moderation_result_storage.get(task_id)

        try:
            await self.redis_storage.insert(task_id, raw_moderation_result)
        except RedisError as error:
            logger.warning('Ошибка записи кэша Redis для task_id=%s: %s', task_id, error)
            CACHE_REQUESTS_TOTAL.labels(result='error').inc()

        return ModerationResultModel(**raw_moderation_result)

    async def get_many(self) -> Sequence[ModerationResultModel]:
        return [
            ModerationResultModel(**raw_moderation_result)
            for raw_moderation_result in await self.moderation_result_storage.get_many()
        ]

    async def delete_by_item_id(
        self, connection: Connection, item_id: int
    ) -> list[int]:
        return await self.moderation_result_storage.delete_by_item_id(
            connection, item_id
        )

    async def invalidate_cache(self, task_ids: Sequence[int]) -> None:
        for task_id in task_ids:
            try:
                await self.redis_storage.delete(task_id)
            except RedisError as error:
                logger.warning(
                    'Ошибка инвалидации кэша Redis для task_id=%s: %s', task_id, error
                )
                CACHE_REQUESTS_TOTAL.labels(result='error').inc()

    async def delete(self, task_id: int) -> ModerationResultModel:
        raw_moderation_result = await self.moderation_result_storage.delete(task_id)
        try:
            await self.redis_storage.delete(task_id)
        except RedisError as error:
            logger.warning(
                'Ошибка инвалидации кэша Redis для task_id=%s: %s', task_id, error
            )
            CACHE_REQUESTS_TOTAL.labels(result='error').inc()
        return ModerationResultModel(**raw_moderation_result)

    async def mark_completed(
        self, connection: Connection, task_id: int, is_violation: bool
    ) -> ModerationResultModel:
        raw_moderation_result = await self.moderation_result_storage.mark_completed(
            connection, task_id, is_violation
        )
        try:
            await self.redis_storage.delete(task_id)
        except RedisError as error:
            logger.warning(
                'Ошибка инвалидации кэша Redis для task_id=%s: %s', task_id, error
            )
            CACHE_REQUESTS_TOTAL.labels(result='error').inc()
        return ModerationResultModel(**raw_moderation_result)

    async def mark_failed(
        self, connection: Connection, task_id: int, error_message: str
    ) -> ModerationResultModel:
        raw_moderation_result = await self.moderation_result_storage.mark_failed(
            connection, task_id, error_message
        )
        try:
            await self.redis_storage.delete(task_id)
        except RedisError as error:
            logger.warning(
                'Ошибка инвалидации кэша Redis для task_id=%s: %s', task_id, error
            )
            CACHE_REQUESTS_TOTAL.labels(result='error').inc()
        return ModerationResultModel(**raw_moderation_result)
