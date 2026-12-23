from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import settings
from asyncpg import Connection, ForeignKeyViolationError
from clients.postgres import get_pg_connection
from errors import ItemNotFoundError, ModerationResultNotFoundError
from models.moderation import ModerationResultModel
from repositories.outbox import OutboxPostgresStorage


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
class ModerationResultRepository:
    moderation_result_storage: ModerationResultStorage = ModerationResultStorage()

    async def create_with_outbox(
        self,
        item_id: int,
    ) -> ModerationResultModel:
        raw_moderation_result = await self.moderation_result_storage.create_with_outbox(
            item_id=item_id,
        )
        return ModerationResultModel(**raw_moderation_result)

    async def get(self, task_id: int) -> ModerationResultModel:
        raw_moderation_result = await self.moderation_result_storage.get(task_id)
        return ModerationResultModel(**raw_moderation_result)

    async def get_many(self) -> Sequence[ModerationResultModel]:
        return [
            ModerationResultModel(**raw_moderation_result)
            for raw_moderation_result in await self.moderation_result_storage.get_many()
        ]

    async def delete(self, task_id: int) -> ModerationResultModel:
        raw_moderation_result = await self.moderation_result_storage.delete(task_id)
        return ModerationResultModel(**raw_moderation_result)

    async def mark_completed(
        self, connection: Connection, task_id: int, is_violation: bool
    ) -> ModerationResultModel:
        raw_moderation_result = await self.moderation_result_storage.mark_completed(
            connection, task_id, is_violation
        )
        return ModerationResultModel(**raw_moderation_result)

    async def mark_failed(
        self, connection: Connection, task_id: int, error_message: str
    ) -> ModerationResultModel:
        raw_moderation_result = await self.moderation_result_storage.mark_failed(
            connection, task_id, error_message
        )
        return ModerationResultModel(**raw_moderation_result)
