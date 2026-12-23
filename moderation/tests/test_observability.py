import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from http import HTTPStatus
from unittest.mock import AsyncMock

import jobs.moderation_worker as worker
import main as main_module
import pytest
import settings
from aiokafka import ConsumerRecord
from dependencies import item_service
from errors import PermanentModerationError, TemporaryModerationError
from fastapi import FastAPI
from fastapi.testclient import TestClient
from observability.middleware import PrometheusMiddleware
from prometheus_client import REGISTRY
from redis.exceptions import ConnectionError as RedisConnectionError
from repositories.items import (
    ItemRepository,
    ItemStorage,
    ItemWithSellerRedisStorage,
)
from repositories.moderation_results import (
    ModerationResultRedisStorage,
    ModerationResultRepository,
    ModerationResultStorage,
)
from services.moderation import ItemService


def _metric(name: str, labels: dict[str, str] | None = None) -> float:
    value = REGISTRY.get_sample_value(name, labels or {})
    return 0.0 if value is None else float(value)


def _make_record(payload: dict, key: str = '1') -> ConsumerRecord:
    return ConsumerRecord(
        topic=settings.MODERATION_TOPIC,
        partition=0,
        offset=0,
        timestamp=0,
        timestamp_type=0,
        key=key.encode('utf-8'),
        value=json.dumps(payload).encode('utf-8'),
        checksum=None,
        serialized_key_size=len(key),
        serialized_value_size=0,
        headers=[],
    )


def test_middleware_uses_route_template_and_unmatched():
    mini_app = FastAPI()
    mini_app.add_middleware(PrometheusMiddleware)

    @mini_app.get('/moderation_result/{task_id}')
    async def get_res(task_id: int) -> dict[str, int]:
        return {'task_id': task_id}

    client = TestClient(mini_app)

    template_labels = {
        'method': 'GET',
        'path': '/moderation_result/{task_id}',
        'status': '200',
    }
    unmatched_labels = {'method': 'GET', 'path': 'unmatched', 'status': '404'}

    before_template = _metric('http_requests_total', template_labels)
    before_unmatched = _metric('http_requests_total', unmatched_labels)

    assert client.get('/moderation_result/1').status_code == HTTPStatus.OK
    assert client.get('/moderation_result/2').status_code == HTTPStatus.OK
    assert client.get('/does-not-exist').status_code == HTTPStatus.NOT_FOUND

    assert _metric('http_requests_total', template_labels) - before_template == 2.0
    assert _metric('http_requests_total', unmatched_labels) - before_unmatched == 1.0


def test_middleware_counts_exception_as_500_and_resets_in_flight():
    mini_app = FastAPI()
    mini_app.add_middleware(PrometheusMiddleware)

    @mini_app.get('/boom')
    async def boom() -> None:
        raise RuntimeError('kaboom')

    client = TestClient(mini_app, raise_server_exceptions=False)
    labels = {'method': 'GET', 'path': '/boom', 'status': '500'}
    before_500 = _metric('http_requests_total', labels)
    before_in_flight = _metric('http_in_flight_requests')

    response = client.get('/boom')
    assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    assert _metric('http_requests_total', labels) - before_500 == 1.0
    assert _metric('http_in_flight_requests') == before_in_flight


def test_model_timeout_returns_503_and_increments_metric(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, 'MODEL_DELAY_MIN_S', 0.1)
    monkeypatch.setattr(settings, 'MODEL_DELAY_MAX_S', 0.1)
    monkeypatch.setattr(settings, 'MODEL_TIMEOUT_S', 0.01)

    svc = ItemService(
        item_repo=AsyncMock(),
        moderation_result_repo=AsyncMock(),
    )
    main_module.app.dependency_overrides[item_service] = lambda: svc
    client = TestClient(main_module.app)

    before_timeout = _metric('model_predictions_total', {'result': 'timeout'})
    try:
        response = client.post(
            '/predict',
            json={
                'seller_id': 1,
                'is_verified_seller': True,
                'item_id': 1,
                'name': 'n',
                'description': 'd',
                'category': 1,
                'images_qty': 1,
            },
        )
    finally:
        main_module.app.dependency_overrides.clear()

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert (
        _metric('model_predictions_total', {'result': 'timeout'}) - before_timeout
        == 1.0
    )


async def test_redis_error_increments_cache_error_metric_and_falls_back():
    raw_task = {
        'id': 10,
        'item_id': 5,
        'status': 'pending',
        'is_violation': None,
        'error_message': None,
        'created_at': '2026-12-23T12:00:00+00:00',
        'processed_at': None,
    }
    pg_storage = AsyncMock(spec=ModerationResultStorage)
    pg_storage.get.return_value = raw_task
    redis_storage = AsyncMock(spec=ModerationResultRedisStorage)
    redis_storage.select.side_effect = RedisConnectionError('down')
    redis_storage.insert.side_effect = RedisConnectionError('down')
    repo = ModerationResultRepository(
        moderation_result_storage=pg_storage,
        redis_storage=redis_storage,
    )

    before_errors = _metric('cache_requests_total', {'result': 'error'})
    result = await repo.get(10)
    assert result.id == 10
    assert _metric('cache_requests_total', {'result': 'error'}) - before_errors == 2.0
    pg_storage.get.assert_awaited_once_with(10)


def test_simple_predict_redis_error_returns_200_and_increments_metric(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, 'MODEL_DELAY_MIN_S', 0.0)
    monkeypatch.setattr(settings, 'MODEL_DELAY_MAX_S', 0.0)

    raw_item = {
        'id': 7,
        'name': 'Phone',
        'description': 'Used',
        'category': 1,
        'images_qty': 2,
        'seller_id': 3,
        'is_closed': False,
        'is_verified_seller': True,
    }
    pg_storage = AsyncMock(spec=ItemStorage)
    pg_storage.get_with_seller.return_value = raw_item
    redis_storage = AsyncMock(spec=ItemWithSellerRedisStorage)
    redis_storage.select.side_effect = RedisConnectionError('down')
    redis_storage.insert.side_effect = RedisConnectionError('down')

    repo = ItemRepository(item_storage=pg_storage, redis_storage=redis_storage)
    svc = ItemService(item_repo=repo, moderation_result_repo=AsyncMock())
    main_module.app.dependency_overrides[item_service] = lambda: svc
    client = TestClient(main_module.app)

    before_errors = _metric('cache_requests_total', {'result': 'error'})
    try:
        response = client.post('/simple_predict', json={'item_id': 7})
    finally:
        main_module.app.dependency_overrides.clear()

    assert response.status_code == HTTPStatus.OK
    assert response.json() is True
    assert _metric('cache_requests_total', {'result': 'error'}) - before_errors == 2.0
    pg_storage.get_with_seller.assert_awaited_once_with(7)


async def test_item_with_seller_cache_hit_and_miss():
    raw_item = {
        'id': 8,
        'name': 'Bike',
        'description': 'Good',
        'category': 2,
        'images_qty': 0,
        'seller_id': 4,
        'is_closed': False,
        'is_verified_seller': False,
    }
    pg_storage = AsyncMock(spec=ItemStorage)
    pg_storage.get_with_seller.return_value = raw_item
    redis_storage = AsyncMock(spec=ItemWithSellerRedisStorage)
    redis_storage.select.side_effect = [None, raw_item]
    repo = ItemRepository(item_storage=pg_storage, redis_storage=redis_storage)

    before_miss = _metric('cache_requests_total', {'result': 'miss'})
    before_hit = _metric('cache_requests_total', {'result': 'hit'})

    first = await repo.get_with_seller(8)
    second = await repo.get_with_seller(8)

    assert first == second
    assert _metric('cache_requests_total', {'result': 'miss'}) - before_miss == 1.0
    assert _metric('cache_requests_total', {'result': 'hit'}) - before_hit == 1.0
    pg_storage.get_with_seller.assert_awaited_once_with(8)
    redis_storage.insert.assert_awaited_once_with(8, raw_item)


def test_health_live_returns_200():
    client = TestClient(main_module.app)
    response = client.get('/health/live')
    assert response.status_code == HTTPStatus.OK
    assert response.json() == {'status': 'ok'}


@pytest.mark.parametrize(
    ('pg_ok', 'redis_ok', 'expected_code', 'expected_status', 'expected_unavailable'),
    [
        (True, True, HTTPStatus.OK, 'ok', []),
        (False, True, HTTPStatus.SERVICE_UNAVAILABLE, 'unready', ['postgres']),
        (True, False, HTTPStatus.OK, 'degraded', ['redis']),
    ],
)
def test_health_ready_states(
    monkeypatch: pytest.MonkeyPatch,
    pg_ok: bool,
    redis_ok: bool,
    expected_code: int,
    expected_status: str,
    expected_unavailable: list[str],
):
    @asynccontextmanager
    async def fake_pg_conn() -> AsyncGenerator[AsyncMock]:
        if not pg_ok:
            raise OSError('pg down')
        yield AsyncMock()

    fake_redis = AsyncMock()
    if not redis_ok:
        fake_redis.ping.side_effect = RedisConnectionError('redis down')

    monkeypatch.setattr(main_module, 'get_pg_connection', fake_pg_conn)
    monkeypatch.setattr(main_module, 'get_redis_client', lambda: fake_redis)

    client = TestClient(main_module.app)
    response = client.get('/health/ready')
    assert response.status_code == expected_code
    assert response.json() == {
        'status': expected_status,
        'unavailable': expected_unavailable,
    }


async def test_worker_metrics_retries_and_dlq(monkeypatch: pytest.MonkeyPatch):
    sleep_mock = AsyncMock()
    monkeypatch.setattr(worker.asyncio, 'sleep', sleep_mock)

    handle_mock = AsyncMock(
        side_effect=[
            TemporaryModerationError('t1'),
            TemporaryModerationError('t2'),
            True,
        ]
    )
    monkeypatch.setattr(worker, 'handle_event', handle_mock)

    before_retries = _metric('moderation_retries_total')
    assert (
        await worker.handle_with_retry(
            AsyncMock(), {'event_id': 'e1', 'task_id': 1, 'item_id': 1}, AsyncMock(), AsyncMock()
        )
        is True
    )
    assert _metric('moderation_retries_total') - before_retries == 2.0

    dlq_producer = AsyncMock()
    monkeypatch.setattr(
        worker, 'handle_event', AsyncMock(side_effect=PermanentModerationError('gone'))
    )
    before_dlq = _metric('moderation_dlq_total')
    msg = _make_record({'event_id': 'e2', 'task_id': 2, 'item_id': 2}, key='2')
    await worker.process_message(
        AsyncMock(), dlq_producer, msg, AsyncMock(), AsyncMock()
    )
    assert _metric('moderation_dlq_total') - before_dlq == 1.0


async def test_bulkhead_rejects_with_503_retry_after_and_increments_metric(
    monkeypatch: pytest.MonkeyPatch,
):
    import asyncio

    monkeypatch.setattr(settings, 'MODEL_MAX_CONCURRENCY', 1)
    monkeypatch.setattr(settings, 'MODEL_QUEUE_TIMEOUT_S', 0.02)
    monkeypatch.setattr(settings, 'MODEL_DELAY_MIN_S', 0.15)
    monkeypatch.setattr(settings, 'MODEL_DELAY_MAX_S', 0.15)

    svc = ItemService(item_repo=AsyncMock(), moderation_result_repo=AsyncMock())
    main_module.app.dependency_overrides[item_service] = lambda: svc

    before_rejected = _metric('model_rejected_total')
    before_in_flight = _metric('model_in_flight')

    async def _call_predict() -> tuple[int, str | None]:
        from httpx import ASGITransport, AsyncClient

        async with AsyncClient(
            transport=ASGITransport(app=main_module.app), base_url='http://test'
        ) as ac:
            resp = await ac.post(
                '/predict',
                json={
                    'seller_id': 1,
                    'is_verified_seller': True,
                    'item_id': 1,
                    'name': 'n',
                    'description': 'd',
                    'category': 1,
                    'images_qty': 1,
                },
            )
            return resp.status_code, resp.headers.get('retry-after')

    try:
        results = await asyncio.gather(_call_predict(), _call_predict())
    finally:
        main_module.app.dependency_overrides.clear()

    statuses = sorted(code for code, _ in results)
    assert statuses == [HTTPStatus.OK, HTTPStatus.SERVICE_UNAVAILABLE]
    rejected_headers = [
        header for code, header in results if code == HTTPStatus.SERVICE_UNAVAILABLE
    ]
    assert rejected_headers == ['1']
    assert _metric('model_rejected_total') - before_rejected == 1.0
    assert _metric('model_in_flight') == before_in_flight


def test_trace_id_middleware_propagates_and_generates():
    import logging

    from observability.logging import JsonLogFormatter, get_trace_id
    from observability.middleware import TraceIdMiddleware

    mini_app = FastAPI()
    mini_app.add_middleware(TraceIdMiddleware)
    captured: dict[str, str | None] = {}

    @mini_app.get('/ping')
    async def ping() -> dict[str, str | None]:
        trace = get_trace_id()
        record = logging.LogRecord(
            name='test',
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg='hello',
            args=(),
            exc_info=None,
        )
        captured['json'] = JsonLogFormatter().format(record)
        return {'trace_id': trace}

    client = TestClient(mini_app)

    resp_custom = client.get('/ping', headers={'X-Request-ID': 'trace-abc-123'})
    assert resp_custom.headers['X-Request-ID'] == 'trace-abc-123'
    assert resp_custom.json() == {'trace_id': 'trace-abc-123'}
    assert captured['json'] is not None
    assert json.loads(captured['json'])['trace_id'] == 'trace-abc-123'

    resp_auto = client.get('/ping')
    generated = resp_auto.headers['X-Request-ID']
    assert generated
    assert resp_auto.json() == {'trace_id': generated}


def test_worker_extracts_trace_id_from_kafka_headers():
    msg = ConsumerRecord(
        topic=settings.MODERATION_TOPIC,
        partition=0,
        offset=0,
        timestamp=0,
        timestamp_type=0,
        key=b'1',
        value=b'{}',
        checksum=None,
        serialized_key_size=1,
        serialized_value_size=2,
        headers=[('trace_id', b'trace-xyz-789')],
    )
    assert worker._extract_trace_id(msg) == 'trace-xyz-789'
