import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import asyncpg
from observability.logging import get_trace_id


@dataclass(frozen=True)
class OutboxPostgresStorage:
    """Работает с таблицей outbox на переданном соединении.

    Соединение передаётся снаружи, чтобы запись в outbox попала
    в ту же транзакцию, что и изменение данных.
    """

    async def insert(
        self,
        connection: asyncpg.Connection,
        topic: str,
        key: str,
        payload: Mapping[str, Any],
        event_id: UUID | None = None,
        trace_id: str | None = None,
    ) -> UUID:
        event_id = event_id or uuid4()
        effective_trace_id = trace_id if trace_id is not None else get_trace_id()
        query = """
            INSERT INTO outbox (event_id, topic, key, payload, trace_id)
            VALUES ($1::UUID, $2::TEXT, $3::TEXT, $4::JSONB, $5::TEXT)
        """
        body = {'event_id': str(event_id), **payload}
        await connection.execute(
            query,
            event_id,
            topic,
            key,
            json.dumps(body, ensure_ascii=False, default=str),
            effective_trace_id,
        )
        return event_id

    async def select_unpublished_for_update(
        self,
        connection: asyncpg.Connection,
        limit: int,
    ) -> Sequence[Mapping[str, Any]]:
        # SKIP LOCKED: несколько relay-процессов не возьмут одни и те же строки.
        # Вызывать внутри транзакции, иначе блокировка сразу снимется.
        query = """
            SELECT id, event_id, topic, key, payload, trace_id
            FROM outbox
            WHERE published_at IS NULL
            ORDER BY id
            LIMIT $1::INTEGER
            FOR UPDATE SKIP LOCKED
        """
        rows = await connection.fetch(query, limit)
        return [{**dict(row), 'payload': json.loads(row['payload'])} for row in rows]

    async def mark_published(
        self, connection: asyncpg.Connection, ids: Sequence[int]
    ) -> None:
        query = """
            UPDATE outbox
            SET published_at = now()
            WHERE id = ANY($1::BIGINT[])
        """
        await connection.execute(query, list(ids))
