from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from errors import ModerationResultNotFoundError
from models.moderation import ModerationResultModel, ModerationStatus
from redis.exceptions import ConnectionError as RedisConnectionError
from repositories.moderation_results import (
    ModerationResultRedisStorage,
    ModerationResultRepository,
    ModerationResultStorage,
)


@pytest.fixture
def task_data():
    return {
        'id': 42,
        'item_id': 7,
        'status': ModerationStatus.PENDING,
        'is_violation': None,
        'error_message': None,
        'created_at': datetime(2026, 12, 23, 12, 0, tzinfo=UTC),
        'processed_at': None,
    }


@pytest.fixture
def postgres(task_data):
    storage = AsyncMock(spec=ModerationResultStorage)
    storage.get.return_value = task_data
    return storage


@pytest.fixture
def redis():
    storage = AsyncMock(spec=ModerationResultRedisStorage)
    storage.select.return_value = None
    return storage


@pytest.fixture
def repository(postgres, redis):
    return ModerationResultRepository(
        moderation_result_storage=postgres,
        redis_storage=redis,
    )


async def test_repo_get_from_postgres_and_fills_redis(
    repository, postgres, redis, task_data
):
    task_id = task_data['id']

    assert await repository.get(task_id) == ModerationResultModel(**task_data)
    redis.select.assert_awaited_once_with(task_id)
    postgres.get.assert_awaited_once_with(task_id)
    redis.insert.assert_awaited_once_with(task_id, task_data)


async def test_repo_only_redis_on_cache_hit(repository, postgres, redis, task_data):
    redis.select.return_value = task_data
    task_id = task_data['id']

    assert await repository.get(task_id) == ModerationResultModel(**task_data)
    redis.select.assert_awaited_once_with(task_id)
    postgres.get.assert_not_awaited()
    redis.insert.assert_not_awaited()


async def test_repo_get_falls_back_to_postgres_when_redis_unavailable(
    repository, postgres, redis, task_data
):
    task_id = task_data['id']
    redis.select.side_effect = RedisConnectionError
    redis.insert.side_effect = RedisConnectionError

    assert await repository.get(task_id) == ModerationResultModel(**task_data)
    postgres.get.assert_awaited_once_with(task_id)
    redis.insert.assert_awaited_once_with(task_id, task_data)


async def test_repo_mark_completed_invalidates_cache(
    repository, postgres, redis, task_data
):
    task_id = task_data['id']
    conn = AsyncMock()
    updated_data = {**task_data, 'status': ModerationStatus.COMPLETED, 'is_violation': True}
    postgres.mark_completed.return_value = updated_data

    result = await repository.mark_completed(conn, task_id, True)
    assert result == ModerationResultModel(**updated_data)
    postgres.mark_completed.assert_awaited_once_with(conn, task_id, True)
    redis.delete.assert_awaited_once_with(task_id)


async def test_repo_mark_failed_invalidates_cache(
    repository, postgres, redis, task_data
):
    task_id = task_data['id']
    conn = AsyncMock()
    updated_data = {
        **task_data,
        'status': ModerationStatus.FAILED,
        'error_message': 'boom',
    }
    postgres.mark_failed.return_value = updated_data

    result = await repository.mark_failed(conn, task_id, 'boom')
    assert result == ModerationResultModel(**updated_data)
    postgres.mark_failed.assert_awaited_once_with(conn, task_id, 'boom')
    redis.delete.assert_awaited_once_with(task_id)


async def test_repo_delete_invalidates_cache(repository, postgres, redis, task_data):
    task_id = task_data['id']
    postgres.delete.return_value = task_data

    assert await repository.delete(task_id) == ModerationResultModel(**task_data)
    postgres.delete.assert_awaited_once_with(task_id)
    redis.delete.assert_awaited_once_with(task_id)


async def test_repo_failed_mark_completed_preserves_cache(
    repository, postgres, redis
):
    conn = AsyncMock()
    postgres.mark_completed.side_effect = ModerationResultNotFoundError

    with pytest.raises(ModerationResultNotFoundError):
        await repository.mark_completed(conn, 999, True)

    redis.delete.assert_not_awaited()


async def test_repo_failed_delete_preserves_cache(repository, postgres, redis):
    postgres.delete.side_effect = ModerationResultNotFoundError

    with pytest.raises(ModerationResultNotFoundError):
        await repository.delete(999)

    redis.delete.assert_not_awaited()


async def test_repo_invalidate_cache_ignores_redis_error(repository, redis):
    redis.delete.side_effect = RedisConnectionError

    await repository.invalidate_cache([1, 2])
    assert redis.delete.await_count == 2
