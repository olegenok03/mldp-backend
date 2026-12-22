import asyncio
import logging
from datetime import timedelta

import asyncpg
from clients.postgres import get_pg_connection

LOCK_ID = 5_000_001
KEEP_PUBLISHED = timedelta(days=1)
KEEP_PROCESSED = timedelta(days=7)

logger = logging.getLogger('outbox_cleanup')


async def cleanup(connection: asyncpg.Connection) -> tuple[int, int] | None:
    acquired = await connection.fetchval(
        'SELECT pg_try_advisory_lock($1::BIGINT)', LOCK_ID
    )
    if not acquired:
        logger.info('Advisory lock %s занят, выход', LOCK_ID)
        return None

    try:
        outbox_result = await connection.execute(
            """
            DELETE FROM outbox
            WHERE published_at IS NOT NULL
              AND published_at < now() - $1::INTERVAL
            """,
            KEEP_PUBLISHED,
        )
        processed_result = await connection.execute(
            """
            DELETE FROM processed_events
            WHERE processed_at < now() - $1::INTERVAL
            """,
            KEEP_PROCESSED,
        )
        deleted_outbox = int(outbox_result.split()[-1])
        deleted_processed = int(processed_result.split()[-1])
        logger.info(
            'Удалено: outbox=%s, processed_events=%s',
            deleted_outbox,
            deleted_processed,
        )
        return deleted_outbox, deleted_processed
    finally:
        await connection.execute('SELECT pg_advisory_unlock($1::BIGINT)', LOCK_ID)


async def main() -> int:
    async with get_pg_connection() as connection:
        await cleanup(connection)
    return 0


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(name)s] %(message)s')
    raise SystemExit(asyncio.run(main()))
