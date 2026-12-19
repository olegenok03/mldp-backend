from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from clients.postgres import get_pg_connection
from errors import AccountNotFoundError, ItemNotFoundError
from models.moderation import AccountModel, ItemModel, ItemWithSellerModel


@dataclass(frozen=True)
class AccountStorage:
    async def create(
        self,
        first_name: str,
        last_name: str,
        is_verified: bool = False,
        violations_qty: int = 0,
    ) -> Mapping[str, Any]:
        query = """
            INSERT INTO account (first_name, last_name, is_verified, violations_qty)
            VALUES ($1, $2, $3, $4)
            RETURNING *
        """
        async with get_pg_connection() as connection:
            row = await connection.fetchrow(
                query, first_name, last_name, is_verified, violations_qty
            )
            if row is None:
                raise RuntimeError('Failed to create account')
            return dict(row)

    async def get(self, account_id: int) -> Mapping[str, Any]:
        query = """
            SELECT * FROM account
            WHERE id = $1::INTEGER
            LIMIT 1
        """
        async with get_pg_connection() as connection:
            row = await connection.fetchrow(query, account_id)

            if row is None:
                raise AccountNotFoundError
            return dict(row)

    async def get_many(self) -> Sequence[Mapping[str, Any]]:
        query = """
            SELECT * FROM account
        """
        async with get_pg_connection() as connection:
            rows = await connection.fetch(query)

            return [dict(row) for row in rows]

    async def delete(self, account_id: int) -> Mapping[str, Any]:
        query = """
            DELETE FROM account
            WHERE id = $1::INTEGER
            RETURNING *
        """
        async with get_pg_connection() as connection:
            row = await connection.fetchrow(query, account_id)

            if row is None:
                raise AccountNotFoundError
            return dict(row)

    async def update(self, account_id: int, **updates: Any) -> Mapping[str, Any]:
        if not updates:
            return await self.get(account_id)

        fields_str = ', '.join(
            f'{key} = ${i + 2}' for i, key in enumerate(updates.keys())
        )

        query = f"""
            UPDATE account
            SET {fields_str}
            WHERE id = $1::INTEGER
            RETURNING *
        """
        async with get_pg_connection() as connection:
            row = await connection.fetchrow(query, account_id, *updates.values())

            if row is None:
                raise AccountNotFoundError
            return dict(row)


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
            VALUES ($1, $2, $3, $4, $5)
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
class AccountRepository:
    account_storage: AccountStorage = AccountStorage()

    async def create(
        self,
        first_name: str,
        last_name: str,
        is_verified: bool = False,
        violations_qty: int = 0,
    ) -> AccountModel:
        raw_account = await self.account_storage.create(
            first_name=first_name,
            last_name=last_name,
            is_verified=is_verified,
            violations_qty=violations_qty,
        )
        return AccountModel(**raw_account)

    async def get(self, account_id: int) -> AccountModel:
        raw_account = await self.account_storage.get(account_id)
        return AccountModel(**raw_account)

    async def get_many(self) -> Sequence[AccountModel]:
        return [
            AccountModel(**raw_account)
            for raw_account in await self.account_storage.get_many()
        ]

    async def delete(self, account_id: int) -> AccountModel:
        raw_account = await self.account_storage.delete(account_id)
        return AccountModel(**raw_account)

    async def update(self, account_id: int, **updates: Any) -> AccountModel:
        raw_account = await self.account_storage.update(account_id, **updates)
        return AccountModel(**raw_account)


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

    async def delete(self, item_id: int) -> ItemModel:
        raw_item = await self.item_storage.delete(item_id)
        return ItemModel(**raw_item)

    async def update(self, item_id: int, **updates: Any) -> ItemModel:
        raw_item = await self.item_storage.update(item_id, **updates)
        return ItemModel(**raw_item)
