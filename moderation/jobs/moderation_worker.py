import asyncio
import json
import logging
import random
import signal
from datetime import UTC, datetime
from typing import Any

import asyncpg
import settings
from aiokafka import AIOKafkaProducer, ConsumerRecord
from clients.kafka import get_kafka_consumer, get_kafka_producer
from clients.postgres import get_pg_connection
from clients.redis import redis_lifespan
from errors import (
    ItemNotFoundError,
    ModelError,
    ModerationResultNotFoundError,
    PermanentModerationError,
    TemporaryModerationError,
)
from observability.logging import (
    configure_json_logging,
    reset_trace_id,
    set_trace_id,
)
from observability.metrics import (
    MODERATION_DLQ_TOTAL,
    MODERATION_MESSAGES_TOTAL,
    MODERATION_RETRIES_TOTAL,
    MODERATION_TASK_E2E_SECONDS,
)
from prometheus_client import start_http_server
from repositories.moderation_results import ModerationResultRepository
from services.moderation import ItemService

MAX_ATTEMPTS = 3
BACKOFF_BASE_S = 0.5
BACKOFF_MAX_DELAY_S = 10.0
BACKOFF_JITTER_S = 0.5

logger = logging.getLogger('moderation_worker')


def parse_event(raw: bytes) -> dict[str, Any]:
    return json.loads(raw.decode('utf-8'))


async def handle_event(
    connection: asyncpg.Connection,
    event: dict[str, Any],
    item_service: ItemService,
    moderation_result_repo: ModerationResultRepository,
) -> bool:
    event_id = event['event_id']
    task_id = int(event['task_id'])
    item_id = int(event['item_id'])

    try:
        async with connection.transaction():
            inserted = await connection.fetchrow(
                """
                INSERT INTO processed_events (event_id)
                VALUES ($1::UUID)
                ON CONFLICT (event_id) DO NOTHING
                RETURNING event_id
                """,
                event_id,
            )
            if inserted is None:
                logger.info('Дубль event_id=%s, пропущен', event_id)
                MODERATION_MESSAGES_TOTAL.labels(status='duplicate').inc()
                return False

            is_violation = await item_service.simple_predict(item_id)
            updated = await moderation_result_repo.mark_completed(
                connection, task_id, is_violation
            )
            MODERATION_MESSAGES_TOTAL.labels(status='completed').inc()
            if updated.processed_at is not None:
                MODERATION_TASK_E2E_SECONDS.observe(
                    (updated.processed_at - updated.created_at).total_seconds()
                )
            return True
    except (ItemNotFoundError, ModerationResultNotFoundError) as error:
        raise PermanentModerationError(str(error)) from error
    except (
        asyncpg.PostgresConnectionError,
        ModelError,
        TimeoutError,
        OSError,
    ) as error:
        raise TemporaryModerationError(str(error)) from error


def backoff_delay(
    attempt: int,
    base: float = BACKOFF_BASE_S,
    max_delay: float = BACKOFF_MAX_DELAY_S,
    jitter: float = BACKOFF_JITTER_S,
) -> float:
    return min(base * 2**attempt, max_delay) + random.uniform(0, jitter)


async def handle_with_retry(
    connection: asyncpg.Connection,
    event: dict[str, Any],
    item_service: ItemService,
    moderation_result_repo: ModerationResultRepository,
) -> bool:
    for attempt in range(MAX_ATTEMPTS - 1):
        try:
            return await handle_event(
                connection, event, item_service, moderation_result_repo
            )
        except TemporaryModerationError as error:
            MODERATION_RETRIES_TOTAL.inc()
            delay = backoff_delay(attempt)
            logger.warning(
                'Временная ошибка (попытка %s/%s): %s; повтор через %.2f с',
                attempt + 1,
                MAX_ATTEMPTS,
                error,
                delay,
            )
            await asyncio.sleep(delay)
    return await handle_event(connection, event, item_service, moderation_result_repo)


async def send_to_dlq(
    producer: AIOKafkaProducer,
    msg: ConsumerRecord,
    error: Exception,
    attempts: int,
) -> None:
    key = msg.key.decode('utf-8') if msg.key else None
    raw_value = msg.value.decode('utf-8', errors='replace') if msg.value else None
    dlq_payload = {
        'error_type': type(error).__name__,
        'error': str(error),
        'attempts': attempts,
        'failed_at': datetime.now(UTC).isoformat(),
        'source': {
            'topic': msg.topic,
            'partition': msg.partition,
            'offset': msg.offset,
        },
        'original': raw_value,
    }
    await producer.send_and_wait(
        settings.MODERATION_DLQ_TOPIC,
        key=key,
        value=dlq_payload,
    )
    MODERATION_DLQ_TOTAL.inc()


async def _fail_task_safely(
    connection: asyncpg.Connection,
    moderation_result_repo: ModerationResultRepository,
    task_id: int,
    error: Exception,
) -> None:
    try:
        await moderation_result_repo.mark_failed(
            connection, task_id, f'{type(error).__name__}: {error}'
        )
        MODERATION_MESSAGES_TOTAL.labels(status='failed').inc()
    except ModerationResultNotFoundError:
        logger.warning('Задача task_id=%s не найдена при переводе в failed', task_id)


def _extract_trace_id(msg: ConsumerRecord) -> str | None:
    if not msg.headers:
        return None
    for header_key, header_value in msg.headers:
        if header_key == 'trace_id' and header_value is not None:
            return header_value.decode('utf-8')
    return None


async def process_message(
    connection: asyncpg.Connection,
    dlq_producer: AIOKafkaProducer,
    msg: ConsumerRecord,
    item_service: ItemService,
    moderation_result_repo: ModerationResultRepository,
) -> None:
    trace_id = _extract_trace_id(msg)
    token = set_trace_id(trace_id)
    try:
        key = msg.key.decode('utf-8') if msg.key else None
        logger.info(
            'Получено сообщение: partition=%s offset=%s key=%s',
            msg.partition,
            msg.offset,
            key,
        )
        task_id: int | None = None
        failure: tuple[Exception, int] | None = None
        try:
            if msg.value is None:
                raise PermanentModerationError('Empty message value')
            event = parse_event(msg.value)
            task_id = int(event['task_id'])
            processed = await handle_with_retry(
                connection, event, item_service, moderation_result_repo
            )
            logger.info('Обработано: %s (новое=%s)', event['event_id'], processed)
        except (PermanentModerationError, KeyError, ValueError) as error:
            logger.error('Постоянная ошибка обработки сообщения: %s', error)
            failure = (error, 1)
        except TemporaryModerationError as error:
            logger.error('Исчерпаны ретраи (%s попыток): %s', MAX_ATTEMPTS, error)
            failure = (error, MAX_ATTEMPTS)
        except Exception as error:
            logger.error('Не удалось обработать сообщение: %s', error)
            failure = (error, 1)

        if failure is not None:
            error, attempts = failure
            await send_to_dlq(dlq_producer, msg, error, attempts=attempts)
            if task_id is not None:
                await _fail_task_safely(
                    connection, moderation_result_repo, task_id, error
                )
    finally:
        reset_trace_id(token)


async def main() -> int:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    def _request_shutdown(_signum: int, _frame: Any) -> None:
        logger.info('Получен сигнал завершения, дообрабатываем текущее сообщение')
        loop.call_soon_threadsafe(stop_event.set)

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, _request_shutdown)

    start_http_server(8001)
    async with (
        get_pg_connection() as connection,
        redis_lifespan(),
        get_kafka_producer() as dlq_producer,
        get_kafka_consumer(
            settings.MODERATION_TOPIC, settings.CONSUMER_GROUP
        ) as consumer,
    ):
        moderation_result_repo = ModerationResultRepository()
        item_service = ItemService(moderation_result_repo=moderation_result_repo)
        logger.info(
            'Читаем %s в группе %s',
            settings.MODERATION_TOPIC,
            settings.CONSUMER_GROUP,
        )
        while not stop_event.is_set():
            records_by_tp = await consumer.getmany(timeout_ms=500, max_records=1)
            for records in records_by_tp.values():
                for msg in records:
                    await process_message(
                        connection,
                        dlq_producer,
                        msg,
                        item_service,
                        moderation_result_repo,
                    )
                    await consumer.commit()
                    if stop_event.is_set():
                        break
    logger.info('Воркер корректно завершён')
    return 0


if __name__ == '__main__':
    configure_json_logging('worker')
    raise SystemExit(asyncio.run(main()))
