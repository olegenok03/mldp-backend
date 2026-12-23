from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from asyncpg import Connection
from clients.postgres import get_pg_connection
from errors import ItemNotFoundError
from models.moderation import ItemModel, ItemWithSellerModel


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
class ItemRepository:
    item_storage: ItemStorage = ItemStorage()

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
        raw_item = await self.item_storage.get_with_seller(item_id)
        return ItemWithSellerModel(**raw_item)

    async def get_many(self) -> Sequence[ItemModel]:
        return [
            ItemModel(**raw_item) for raw_item in await self.item_storage.get_many()
        ]

    async def close(self, connection: Connection, item_id: int) -> ItemModel:
        raw_item = await self.item_storage.close(connection, item_id)
        return ItemModel(**raw_item)

    async def delete(self, item_id: int) -> ItemModel:
        raw_item = await self.item_storage.delete(item_id)
        return ItemModel(**raw_item)

    async def update(self, item_id: int, **updates: Any) -> ItemModel:
        raw_item = await self.item_storage.update(item_id, **updates)
        return ItemModel(**raw_item)
