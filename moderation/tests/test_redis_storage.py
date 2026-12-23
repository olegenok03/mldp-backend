from datetime import UTC, datetime

import pytest
from clients.redis import get_redis_client, redis_lifespan
from repositories.moderation_results import ModerationResultRedisStorage

pytestmark = pytest.mark.integration


@pytest.fixture
def sample_result():
    return {
        'id': 999_001,
        'item_id': 7,
        'status': 'pending',
        'is_violation': None,
        'error_message': None,
        'created_at': datetime(2026, 12, 23, 12, 0, tzinfo=UTC).isoformat(),
        'processed_at': None,
    }


async def test_redis_storage_insert_select_ttl_delete(sample_result):
    task_id = sample_result['id']
    key = f'moderation_result.{task_id}'

    async with redis_lifespan():
        redis = get_redis_client()
        storage = ModerationResultRedisStorage(client=redis)
        await storage.delete(task_id)

        try:
            assert await storage.select(task_id) is None

            await storage.insert(task_id, sample_result)
            assert await storage.select(task_id) == sample_result

            ttl = await redis.ttl(key)
            min_ttl = int(
                (
                    storage.MODERATION_RESULT_REDIS_TTL
                    - storage.MODERATION_RESULT_REDIS_TTL_JITTER
                ).total_seconds()
            )
            max_ttl = int(
                (
                    storage.MODERATION_RESULT_REDIS_TTL
                    + storage.MODERATION_RESULT_REDIS_TTL_JITTER
                ).total_seconds()
            )
            assert min_ttl - 1 <= ttl <= max_ttl

            await storage.delete(task_id)
            assert await storage.select(task_id) is None
        finally:
            await storage.delete(task_id)
