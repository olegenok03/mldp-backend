import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from random import randint
from typing import Any

from asyncpg import Connection
from clients.postgres import get_pg_connection
from clients.redis import get_redis_client
from errors import ItemNotFoundError
from models.moderation import ItemModel, ItemWithSellerModel
from observability.metrics import CACHE_REQUESTS_TOTAL
from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ItemStorage:
    async def create(
        self,
        name: str,
        description: str,
        category: int,
        images_qty: int,
        seller_id: int,
    ) -> Mapping[str, Any]:
        query = """
            INSERT INTO item (name, description, category, images_qty, seller_id)
            VALUES ($1::TEXT, $2::TEXT, $3::INTEGER, $4::INTEGER, $5::INTEGER)
            RETURNING *
        """
        async with get_pg_connection() as connection:
            row = await connection.fetchrow(
                query, name, description, category, images_qty, seller_id
            )
            if row is None:
                raise RuntimeError('Failed to create item')
            return dict(row)

    async def get(self, item_id: int) -> Mapping[str, Any]:
        query = """
            SELECT * FROM item
            WHERE id = $1::INTEGER
            LIMIT 1
        """
        async with get_pg_connection() as connection:
            row = await connection.fetchrow(query, item_id)

            if row is None:
                raise ItemNotFoundError
            return dict(row)

    async def get_with_seller(self, item_id: int) -> Mapping[str, Any]:
        query = """
            SELECT
                i.id,
                i.name,
                i.description,
                i.category,
                i.images_qty,
                i.seller_id,
                i.is_closed,
                a.is_verified AS is_verified_seller
            FROM item i
            JOIN account a ON a.id = i.seller_id
            WHERE i.id = $1::INTEGER
            LIMIT 1
        """
        async with get_pg_connection() as connection:
            row = await connection.fetchrow(query, item_id)

            if row is None:
                raise ItemNotFoundError
            return dict(row)

    async def get_many(self) -> Sequence[Mapping[str, Any]]:
        query = """
            SELECT * FROM item
        """
        async with get_pg_connection() as connection:
            rows = await connection.fetch(query)

            return [dict(row) for row in rows]

    async def close(self, connection: Connection, item_id: int) -> Mapping[str, Any]:
        query = """
            UPDATE item
            SET is_closed = TRUE
            WHERE id = $1::INTEGER
            RETURNING *
        """
        row = await connection.fetchrow(query, item_id)
        if row is None:
            raise ItemNotFoundError
        return dict(row)

    async def delete(self, item_id: int) -> Mapping[str, Any]:
        query = """
            DELETE FROM item
            WHERE id = $1::INTEGER
            RETURNING *
        """
        async with get_pg_connection() as connection:
            row = await connection.fetchrow(query, item_id)

            if row is None:
                raise ItemNotFoundError
            return dict(row)

    async def update(self, item_id: int, **updates: Any) -> Mapping[str, Any]:
        if not updates:
            return await self.get(item_id)

        fields_str = ', '.join(
            f'{key} = ${i + 2}' for i, key in enumerate(updates.keys())
        )

        query = f"""
            UPDATE item
            SET {fields_str}
            WHERE id = $1::INTEGER
            RETURNING *
        """
        async with get_pg_connection() as connection:
            row = await connection.fetchrow(query, item_id, *updates.values())

            if row is None:
                raise ItemNotFoundError
            return dict(row)


@dataclass(frozen=True)
class ItemWithSellerRedisStorage:
    ITEM_WITH_SELLER_REDIS_TTL = timedelta(minutes=15)
    ITEM_WITH_SELLER_REDIS_TTL_JITTER = timedelta(minutes=3)

    client: Redis = field(default_factory=get_redis_client)

    async def select(self, item_id: int) -> Mapping[str, Any] | None:
        value = await self.client.get(self._key(item_id))
        return json.loads(value) if value is not None else None

    async def insert(self, item_id: int, raw_item: Mapping[str, Any]) -> None:
        jitter_seconds = int(self.ITEM_WITH_SELLER_REDIS_TTL_JITTER.total_seconds())
        ttl = self.ITEM_WITH_SELLER_REDIS_TTL + timedelta(
            seconds=randint(-jitter_seconds, jitter_seconds)
        )
        await self.client.set(
            self._key(item_id),
            json.dumps(dict(raw_item), default=str),
            ex=ttl,
        )

    async def delete(self, item_id: int) -> None:
        await self.client.delete(self._key(item_id))

    @staticmethod
    def _key(item_id: int) -> str:
        return f'item_with_seller.{item_id}'


@dataclass(frozen=True)
class ItemRepository:
    item_storage: ItemStorage = field(default_factory=ItemStorage)
    redis_storage: ItemWithSellerRedisStorage = field(
        default_factory=ItemWithSellerRedisStorage
    )

    async def create(
        self,
        seller_id: int,
        name: str,
        description: str,
        category: int,
        images_qty: int,
    ) -> ItemModel:
        raw_item = await self.item_storage.create(
            seller_id=seller_id,
            name=name,
            description=description,
            category=category,
            images_qty=images_qty,
        )
        return ItemModel(**raw_item)

    async def get(self, item_id: int) -> ItemModel:
        raw_item = await self.item_storage.get(item_id)
        return ItemModel(**raw_item)

    async def get_with_seller(self, item_id: int) -> ItemWithSellerModel:
        try:
            raw_item = await self.redis_storage.select(item_id)
            if raw_item is not None:
                CACHE_REQUESTS_TOTAL.labels(result='hit').inc()
                return ItemWithSellerModel(**raw_item)
            CACHE_REQUESTS_TOTAL.labels(result='miss').inc()
        except RedisError as error:
            logger.warning(
                'Ошибка чтения кэша Redis для item_id=%s: %s', item_id, error
            )
            CACHE_REQUESTS_TOTAL.labels(result='error').inc()

        raw_item = await self.item_storage.get_with_seller(item_id)

        try:
            await self.redis_storage.insert(item_id, raw_item)
        except RedisError as error:
            logger.warning(
                'Ошибка записи кэша Redis для item_id=%s: %s', item_id, error
            )
            CACHE_REQUESTS_TOTAL.labels(result='error').inc()

        return ItemWithSellerModel(**raw_item)

    async def invalidate_cache(self, item_id: int) -> None:
        try:
            await self.redis_storage.delete(item_id)
        except RedisError as error:
            logger.warning(
                'Ошибка инвалидации кэша Redis для item_id=%s: %s', item_id, error
            )
            CACHE_REQUESTS_TOTAL.labels(result='error').inc()

    async def get_many(self) -> Sequence[ItemModel]:
        return [
            ItemModel(**raw_item) for raw_item in await self.item_storage.get_many()
        ]

    async def close(self, connection: Connection, item_id: int) -> ItemModel:
        raw_item = await self.item_storage.close(connection, item_id)
        return ItemModel(**raw_item)

    async def delete(self, item_id: int) -> ItemModel:
        raw_item = await self.item_storage.delete(item_id)
        await self.invalidate_cache(item_id)
        return ItemModel(**raw_item)

    async def update(self, item_id: int, **updates: Any) -> ItemModel:
        raw_item = await self.item_storage.update(item_id, **updates)
        await self.invalidate_cache(item_id)
        return ItemModel(**raw_item)
