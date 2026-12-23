import asyncio
import contextlib
import logging

import asyncpg
from aiokafka import AIOKafkaProducer
from aiokafka.errors import KafkaError
from clients.kafka import get_kafka_producer
from clients.postgres import get_pg_connection
from observability.logging import (
    configure_json_logging,
    reset_trace_id,
    set_trace_id,
)
from observability.metrics import (
    OUTBOX_OLDEST_UNPUBLISHED_AGE_SECONDS,
    OUTBOX_UNPUBLISHED,
)
from prometheus_client import start_http_server
from repositories.outbox import OutboxPostgresStorage

BATCH_SIZE = 100
POLL_INTERVAL_S = 1.0
RECONNECT_INTERVAL_S = 5.0

logger = logging.getLogger('outbox_relay')
outbox = OutboxPostgresStorage()


async def update_outbox_metrics(connection: asyncpg.Connection) -> None:
    row = await connection.fetchrow(
        """
        SELECT
            count(*) AS unpublished,
            COALESCE(EXTRACT(EPOCH FROM (now() - min(created_at))), 0) AS oldest_age_s
        FROM outbox
        WHERE published_at IS NULL
        """
    )
    if row is None:
        return
    OUTBOX_UNPUBLISHED.set(int(row['unpublished']))
    OUTBOX_OLDEST_UNPUBLISHED_AGE_SECONDS.set(float(row['oldest_age_s']))


async def publish_batch(producer: AIOKafkaProducer, limit: int = BATCH_SIZE) -> int:
    async with get_pg_connection() as connection, connection.transaction():
        rows = await outbox.select_unpublished_for_update(connection, limit)
        if not rows:
            await update_outbox_metrics(connection)
            return 0

        for row in rows:
            trace_id = row.get('trace_id')
            headers = (
                [('trace_id', str(trace_id).encode('utf-8'))]
                if trace_id
                else None
            )
            token = set_trace_id(str(trace_id) if trace_id else None)
            try:
                await producer.send_and_wait(
                    row['topic'],
                    key=row['key'],
                    value=row['payload'],
                    headers=headers,
                )
                logger.info(
                    'Опубликовано событие event_id=%s в topic=%s key=%s',
                    row['event_id'],
                    row['topic'],
                    row['key'],
                )
            finally:
                reset_trace_id(token)

        await outbox.mark_published(connection, [row['id'] for row in rows])
        await update_outbox_metrics(connection)
        return len(rows)


async def main() -> None:
    start_http_server(8002)
    while True:
        try:
            async with get_kafka_producer() as producer:
                logger.info('Relay запущен')
                while True:
                    published = await publish_batch(producer)
                    if published == 0:
                        await asyncio.sleep(POLL_INTERVAL_S)
        except KafkaError as error:
            logger.warning(
                'Kafka недоступна (%s), повтор через %s с', error, RECONNECT_INTERVAL_S
            )
            await asyncio.sleep(RECONNECT_INTERVAL_S)


if __name__ == '__main__':
    configure_json_logging('relay')
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
