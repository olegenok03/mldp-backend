import asyncio
import json
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import jobs.moderation_worker as worker
import jobs.outbox_relay as relay
import pytest
import settings
from aiokafka import ConsumerRecord
from clients.postgres import get_pg_connection
from clients.redis import get_redis_client, redis_lifespan
from errors import PermanentModerationError, TemporaryModerationError
from fastapi.testclient import TestClient
from models.moderation import AccountModel, ItemModel, ModerationStatus
from repositories.items import ItemRepository
from repositories.moderation_results import (
    ModerationResultRepository,
    ModerationResultStorage,
)
from repositories.outbox import OutboxPostgresStorage
from services.moderation import ItemService

pytestmark = pytest.mark.integration


def _make_record(
    payload: dict[str, Any],
    key: str = '1',
    offset: int = 0,
) -> ConsumerRecord:
    return ConsumerRecord(
        topic=settings.MODERATION_TOPIC,
        partition=0,
        offset=offset,
        timestamp=0,
        timestamp_type=0,
        key=key.encode('utf-8'),
        value=json.dumps(payload).encode('utf-8'),
        checksum=None,
        serialized_key_size=len(key),
        serialized_value_size=0,
        headers=[],
    )


def test_async_predict_creates_task_and_outbox_event(
    app_client: TestClient,
    make_account: Callable[..., AccountModel],
    make_item: Callable[..., ItemModel],
    cleanup_moderation_data: list[tuple[int, str | None]],
):
    account = make_account(is_verified=True)
    item = make_item(seller_id=account.id, images_qty=0)
    cleanup_moderation_data.append((item.id, None))

    response = app_client.post('/async_predict', json={'item_id': item.id})

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body['status'] == ModerationStatus.PENDING
    task_id = body['task_id']
    assert isinstance(task_id, int) and task_id > 0

    async def _fetch() -> tuple[Any, Any]:
        async with get_pg_connection() as connection:
            task_row = await connection.fetchrow(
                'SELECT * FROM moderation_results WHERE id = $1::INTEGER', task_id
            )
            outbox_row = await connection.fetchrow(
                'SELECT * FROM outbox WHERE key = $1::TEXT', str(item.id)
            )
            return task_row, outbox_row

    task_row, outbox_row = asyncio.run(_fetch())
    assert task_row is not None
    assert task_row['status'] == ModerationStatus.PENDING
    assert task_row['is_violation'] is None
    assert outbox_row is not None
    assert outbox_row['topic'] == settings.MODERATION_TOPIC
    assert outbox_row['published_at'] is None

    payload = json.loads(outbox_row['payload'])
    assert payload['task_id'] == task_id
    assert payload['item_id'] == item.id
    assert payload['event_id'] == str(outbox_row['event_id'])


def test_async_predict_item_not_found(app_client: TestClient):
    response = app_client.post('/async_predict', json={'item_id': 999_999_999})
    assert response.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.parametrize(
    'payload',
    [
        {},
        {'item_id': 0},
        {'item_id': -5},
        {'item_id': 'not_an_int'},
    ],
)
def test_async_predict_validation(app_client: TestClient, payload: dict[str, Any]):
    response = app_client.post('/async_predict', json=payload)
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


def test_get_moderation_result_all_statuses_and_404(
    app_client: TestClient,
    make_account: Callable[..., AccountModel],
    make_item: Callable[..., ItemModel],
    moderation_result_repo: ModerationResultRepository,
    cleanup_moderation_data: list[tuple[int, str | None]],
):
    account = make_account(is_verified=True)
    item = make_item(seller_id=account.id)
    cleanup_moderation_data.append((item.id, None))

    portal = app_client.portal
    assert portal is not None

    task = portal.call(moderation_result_repo.create_with_outbox, item.id)

    resp_pending = app_client.get(f'/moderation_result/{task.id}')
    assert resp_pending.status_code == HTTPStatus.OK
    assert resp_pending.json() == {
        'task_id': task.id,
        'status': 'pending',
        'is_violation': None,
        'error_message': None,
    }

    async def _set_completed() -> None:
        async with get_pg_connection() as connection:
            await moderation_result_repo.mark_completed(connection, task.id, True)

    portal.call(_set_completed)
    resp_completed = app_client.get(f'/moderation_result/{task.id}')
    assert resp_completed.status_code == HTTPStatus.OK
    assert resp_completed.json() == {
        'task_id': task.id,
        'status': 'completed',
        'is_violation': True,
        'error_message': None,
    }

    async def _set_failed() -> None:
        async with get_pg_connection() as connection:
            await moderation_result_repo.mark_failed(connection, task.id, 'boom')

    portal.call(_set_failed)
    resp_failed = app_client.get(f'/moderation_result/{task.id}')
    assert resp_failed.status_code == HTTPStatus.OK
    assert resp_failed.json() == {
        'task_id': task.id,
        'status': 'failed',
        'is_violation': True,
        'error_message': 'boom',
    }

    resp_404 = app_client.get('/moderation_result/999999999')
    assert resp_404.status_code == HTTPStatus.NOT_FOUND


def test_create_with_outbox_rolls_back_on_outbox_failure(
    make_account: Callable[..., AccountModel],
    make_item: Callable[..., ItemModel],
    cleanup_moderation_data: list[tuple[int, str | None]],
):
    account = make_account(is_verified=True)
    item = make_item(seller_id=account.id)
    cleanup_moderation_data.append((item.id, None))

    class FailingOutboxStorage(OutboxPostgresStorage):
        async def insert(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError('outbox insert failed')

    storage = ModerationResultStorage(outbox_storage=FailingOutboxStorage())

    with pytest.raises(RuntimeError, match='outbox insert failed'):
        asyncio.run(storage.create_with_outbox(item.id))

    async def _count_tasks() -> int:
        async with get_pg_connection() as connection:
            count = await connection.fetchval(
                'SELECT count(*) FROM moderation_results WHERE item_id = $1::INTEGER',
                item.id,
            )
            assert count is not None
            return int(count)

    assert asyncio.run(_count_tasks()) == 0


def test_outbox_relay_publishes_only_unpublished(
    make_account: Callable[..., AccountModel],
    make_item: Callable[..., ItemModel],
    moderation_result_repo: ModerationResultRepository,
    cleanup_moderation_data: list[tuple[int, str | None]],
):
    account = make_account(is_verified=True)
    item = make_item(seller_id=account.id)
    cleanup_moderation_data.append((item.id, None))

    asyncio.run(moderation_result_repo.create_with_outbox(item.id))
    producer = AsyncMock()

    published_first = asyncio.run(relay.publish_batch(producer))
    assert published_first >= 1
    sent_keys = [call.kwargs['key'] for call in producer.send_and_wait.await_args_list]
    assert str(item.id) in sent_keys

    producer.reset_mock()
    published_second = asyncio.run(relay.publish_batch(producer))
    assert published_second == 0
    producer.send_and_wait.assert_not_awaited()


def test_worker_idempotent_double_processing(
    make_account: Callable[..., AccountModel],
    make_item: Callable[..., ItemModel],
    cleanup_moderation_data: list[tuple[int, str | None]],
):
    account = make_account(is_verified=True)
    item = make_item(seller_id=account.id, images_qty=0)
    event_id = str(uuid4())
    cleanup_moderation_data.append((item.id, event_id))

    predict_mock = AsyncMock(return_value=True)
    fake_service: ItemService = AsyncMock(simple_predict=predict_mock)

    async def _run() -> None:
        async with redis_lifespan():
            repo = ModerationResultRepository()
            task = await repo.create_with_outbox(item.id)
            event = {'event_id': event_id, 'task_id': task.id, 'item_id': item.id}

            async with get_pg_connection() as connection:
                first = await worker.handle_event(connection, event, fake_service, repo)
                second = await worker.handle_event(
                    connection, event, fake_service, repo
                )

            assert first is True
            assert second is False
            assert predict_mock.await_count == 1

            updated = await repo.get(task.id)
            assert updated.status == ModerationStatus.COMPLETED
            assert updated.is_violation is True

    asyncio.run(_run())


def test_worker_retries_temporary_error_then_succeeds(
    make_account: Callable[..., AccountModel],
    make_item: Callable[..., ItemModel],
    cleanup_moderation_data: list[tuple[int, str | None]],
    monkeypatch: pytest.MonkeyPatch,
):
    account = make_account(is_verified=True)
    item = make_item(seller_id=account.id, images_qty=0)
    event_id = str(uuid4())
    cleanup_moderation_data.append((item.id, event_id))

    predict_mock = AsyncMock(side_effect=[TimeoutError('t1'), TimeoutError('t2'), True])
    fake_service: ItemService = AsyncMock(simple_predict=predict_mock)
    sleep_mock = AsyncMock()
    monkeypatch.setattr(worker.asyncio, 'sleep', sleep_mock)

    async def _run() -> None:
        async with redis_lifespan():
            repo = ModerationResultRepository()
            task = await repo.create_with_outbox(item.id)
            event = {'event_id': event_id, 'task_id': task.id, 'item_id': item.id}

            async with get_pg_connection() as connection:
                result = await worker.handle_with_retry(
                    connection, event, fake_service, repo
                )

            assert result is True
            assert predict_mock.await_count == 3
            assert sleep_mock.await_count == 2

            updated = await repo.get(task.id)
            assert updated.status == ModerationStatus.COMPLETED
            assert updated.is_violation is True

    asyncio.run(_run())


def test_worker_permanent_error_goes_to_dlq_without_retry(
    make_account: Callable[..., AccountModel],
    make_item: Callable[..., ItemModel],
    cleanup_moderation_data: list[tuple[int, str | None]],
    monkeypatch: pytest.MonkeyPatch,
):
    account = make_account(is_verified=True)
    item = make_item(seller_id=account.id)
    event_id = str(uuid4())
    cleanup_moderation_data.append((item.id, event_id))

    handle_event_mock = AsyncMock(side_effect=PermanentModerationError('item deleted'))
    sleep_mock = AsyncMock()
    dlq_producer = AsyncMock()
    fake_service: ItemService = AsyncMock()
    monkeypatch.setattr(worker, 'handle_event', handle_event_mock)
    monkeypatch.setattr(worker.asyncio, 'sleep', sleep_mock)

    async def _run() -> None:
        async with redis_lifespan():
            repo = ModerationResultRepository()
            task = await repo.create_with_outbox(item.id)
            event = {'event_id': event_id, 'task_id': task.id, 'item_id': item.id}
            msg = _make_record(event, key=str(item.id))

            async with get_pg_connection() as connection:
                await worker.process_message(
                    connection, dlq_producer, msg, fake_service, repo
                )

            assert handle_event_mock.await_count == 1
            sleep_mock.assert_not_awaited()
            dlq_producer.send_and_wait.assert_awaited_once()
            args, kwargs = dlq_producer.send_and_wait.await_args
            assert args[0] == settings.MODERATION_DLQ_TOPIC
            assert kwargs['key'] == str(item.id)
            assert kwargs['value']['error_type'] == 'PermanentModerationError'
            assert kwargs['value']['attempts'] == 1

            updated = await repo.get(task.id)
            assert updated.status == ModerationStatus.FAILED
            assert updated.error_message is not None

    asyncio.run(_run())


def test_worker_exhausted_retries_go_to_dlq(
    make_account: Callable[..., AccountModel],
    make_item: Callable[..., ItemModel],
    cleanup_moderation_data: list[tuple[int, str | None]],
    monkeypatch: pytest.MonkeyPatch,
):
    account = make_account(is_verified=True)
    item = make_item(seller_id=account.id)
    event_id = str(uuid4())
    cleanup_moderation_data.append((item.id, event_id))

    handle_event_mock = AsyncMock(side_effect=TemporaryModerationError('db down'))
    sleep_mock = AsyncMock()
    dlq_producer = AsyncMock()
    fake_service: ItemService = AsyncMock()
    monkeypatch.setattr(worker, 'handle_event', handle_event_mock)
    monkeypatch.setattr(worker.asyncio, 'sleep', sleep_mock)

    async def _run() -> None:
        async with redis_lifespan():
            repo = ModerationResultRepository()
            task = await repo.create_with_outbox(item.id)
            event = {'event_id': event_id, 'task_id': task.id, 'item_id': item.id}
            msg = _make_record(event, key=str(item.id))

            async with get_pg_connection() as connection:
                await worker.process_message(
                    connection, dlq_producer, msg, fake_service, repo
                )

            assert handle_event_mock.await_count == worker.MAX_ATTEMPTS
            assert sleep_mock.await_count == worker.MAX_ATTEMPTS - 1
            dlq_producer.send_and_wait.assert_awaited_once()
            _, kwargs = dlq_producer.send_and_wait.await_args
            assert kwargs['value']['attempts'] == worker.MAX_ATTEMPTS
            assert kwargs['value']['error_type'] == 'TemporaryModerationError'

            updated = await repo.get(task.id)
            assert updated.status == ModerationStatus.FAILED

    asyncio.run(_run())


@pytest.mark.parametrize(
    ('attempt', 'expected_base'),
    [
        (0, 0.5),
        (1, 1.0),
        (2, 2.0),
        (10, 10.0),
    ],
)
def test_backoff_delay_bounds(attempt: int, expected_base: float):
    for _ in range(20):
        delay = worker.backoff_delay(attempt, base=0.5, max_delay=10.0, jitter=0.5)
        assert expected_base <= delay <= expected_base + 0.5


def test_background_audit_log_written_after_simple_predict(
    app_client: TestClient,
    make_account: Callable[..., AccountModel],
    make_item: Callable[..., ItemModel],
    isolated_audit_log: Path,
):
    account = make_account(is_verified=True)
    item = make_item(seller_id=account.id, images_qty=0)

    response = app_client.post('/simple_predict', json={'item_id': item.id})

    assert response.status_code == HTTPStatus.OK
    assert response.json() is True
    assert isolated_audit_log.exists()

    lines = isolated_audit_log.read_text(encoding='utf-8').strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record['item_id'] == item.id
    assert record['result'] is True
    assert record['endpoint'] == '/simple_predict'
    assert 'timestamp' in record


def test_close_item_marks_closed_deletes_results_and_invalidates_cache(
    app_client: TestClient,
    make_account: Callable[..., AccountModel],
    make_item: Callable[..., ItemModel],
    item_repo: ItemRepository,
    moderation_result_repo: ModerationResultRepository,
    cleanup_moderation_data: list[tuple[int, str | None]],
):
    account = make_account(is_verified=True)
    item = make_item(seller_id=account.id)
    cleanup_moderation_data.append((item.id, None))

    task = asyncio.run(moderation_result_repo.create_with_outbox(item.id))
    assert app_client.get(f'/moderation_result/{task.id}').status_code == HTTPStatus.OK

    redis = get_redis_client()
    portal = app_client.portal
    assert portal is not None
    key = f'moderation_result.{task.id}'
    assert portal.call(redis.exists, key) == 1

    response = app_client.post('/close', json={'item_id': item.id})
    assert response.status_code == HTTPStatus.OK
    assert response.json() == {'item_id': item.id, 'is_closed': True}

    closed_item = asyncio.run(item_repo.get(item.id))
    assert closed_item.is_closed is True
    assert (
        app_client.get(f'/moderation_result/{task.id}').status_code
        == HTTPStatus.NOT_FOUND
    )
    assert portal.call(redis.exists, key) == 0


def test_close_item_not_found(app_client: TestClient):
    response = app_client.post('/close', json={'item_id': 999_999_999})
    assert response.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.parametrize(
    'payload',
    [
        {},
        {'item_id': 0},
        {'item_id': -1},
        {'item_id': 'bad'},
    ],
)
def test_close_item_validation(app_client: TestClient, payload: dict[str, Any]):
    response = app_client.post('/close', json=payload)
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
