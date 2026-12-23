import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import settings
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer


def _serialize_value(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, default=str).encode('utf-8')


def _serialize_key(key: str | None) -> bytes | None:
    return None if key is None else key.encode('utf-8')


@asynccontextmanager
async def get_kafka_producer() -> AsyncGenerator[AIOKafkaProducer]:
    producer = AIOKafkaProducer(
        bootstrap_servers=settings.KAFKA_BOOTSTRAP,
        value_serializer=_serialize_value,
        key_serializer=_serialize_key,
        # Ждём подтверждения от всех реплик и не пишем дубли при ретраях продьюсера.
        acks='all',
        enable_idempotence=True,
    )
    await producer.start()
    try:
        yield producer
    finally:
        await producer.stop()


@asynccontextmanager
async def get_kafka_consumer(
    topic: str, group_id: str
) -> AsyncGenerator[AIOKafkaConsumer]:
    consumer = AIOKafkaConsumer(
        topic,
        bootstrap_servers=settings.KAFKA_BOOTSTRAP,
        group_id=group_id,
        # Коммитим offset вручную и только после обработки: это at-least-once.
        enable_auto_commit=False,
        auto_offset_reset='earliest',
    )
    await consumer.start()
    try:
        yield consumer
    finally:
        await consumer.stop()
