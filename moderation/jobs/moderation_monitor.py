import asyncio
import json
import sys
from datetime import UTC, datetime
from typing import Any

import settings
from clients.postgres import get_pg_connection

if sys.platform != 'win32':
    import fcntl

LOG_FILE = settings.LOGS_DIR / 'moderation_monitor.log'
LOCK_FILE = settings.LOGS_DIR / 'moderation_monitor.lock'
ALERT_THRESHOLD_S = 10 * 60


async def collect_metrics() -> dict[str, Any]:
    checked_at = datetime.now(UTC).isoformat()
    query = """
        SELECT
            (SELECT count(*) FROM moderation_results WHERE status = 'pending') AS pending_count,
            (
                SELECT EXTRACT(EPOCH FROM (now() - min(created_at)))
                FROM moderation_results
                WHERE status = 'pending'
            ) AS oldest_pending_age_s,
            (SELECT count(*) FROM outbox WHERE published_at IS NULL) AS unpublished_outbox_count,
            (
                SELECT EXTRACT(EPOCH FROM (now() - min(created_at)))
                FROM outbox
                WHERE published_at IS NULL
            ) AS oldest_outbox_age_s,
            (
                SELECT count(*)
                FROM moderation_results
                WHERE status = 'failed'
                  AND processed_at >= now() - INTERVAL '1 hour'
            ) AS failed_last_hour_count
    """
    try:
        async with get_pg_connection() as connection:
            row = await connection.fetchrow(query)
        if row is None:
            raise RuntimeError('Empty metrics result')

        oldest_pending_age_s = (
            float(row['oldest_pending_age_s'])
            if row['oldest_pending_age_s'] is not None
            else None
        )
        oldest_outbox_age_s = (
            float(row['oldest_outbox_age_s'])
            if row['oldest_outbox_age_s'] is not None
            else None
        )
        return {
            'checked_at': checked_at,
            'ok': True,
            'pending_count': int(row['pending_count']),
            'oldest_pending_age_s': oldest_pending_age_s,
            'unpublished_outbox_count': int(row['unpublished_outbox_count']),
            'oldest_outbox_age_s': oldest_outbox_age_s,
            'failed_last_hour_count': int(row['failed_last_hour_count']),
            'alert': (
                oldest_pending_age_s is not None
                and oldest_pending_age_s > ALERT_THRESHOLD_S
            ),
        }
    except Exception as error:  # noqa: BLE001
        return {
            'checked_at': checked_at,
            'ok': False,
            'error': str(error),
        }


def write_log(record: dict[str, Any]) -> None:
    settings.LOGS_DIR.mkdir(exist_ok=True)
    with LOG_FILE.open('a', encoding='utf-8') as file:
        file.write(json.dumps(record, ensure_ascii=False) + '\n')


def main() -> int:
    settings.LOGS_DIR.mkdir(exist_ok=True)

    with LOCK_FILE.open('w', encoding='utf-8') as lock_file:
        if sys.platform != 'win32':
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 0

        record = asyncio.run(collect_metrics())
        write_log(record)
        print(json.dumps(record, ensure_ascii=False))
        return 0 if record['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
