import asyncio
import random
import time
from dataclasses import dataclass, field

import settings
from clients.postgres import get_pg_connection
from errors import ModelError, ModelOverloadedError
from models.moderation import ItemModel, ModerationResultModel
from observability.metrics import (
    MODEL_IN_FLIGHT,
    MODEL_PREDICTION_DURATION_SECONDS,
    MODEL_PREDICTIONS_TOTAL,
    MODEL_REJECTED_TOTAL,
)
from repositories.items import ItemRepository
from repositories.moderation_results import ModerationResultRepository

_model_semaphore: asyncio.Semaphore | None = None
_model_semaphore_loop: asyncio.AbstractEventLoop | None = None
_model_semaphore_limit: int = 0


def _get_model_semaphore() -> asyncio.Semaphore | None:
    global _model_semaphore, _model_semaphore_loop, _model_semaphore_limit
    limit = settings.MODEL_MAX_CONCURRENCY
    if limit <= 0:
        return None
    loop = asyncio.get_running_loop()
    if (
        _model_semaphore is None
        or _model_semaphore_loop is not loop
        or _model_semaphore_limit != limit
    ):
        _model_semaphore = asyncio.Semaphore(limit)
        _model_semaphore_loop = loop
        _model_semaphore_limit = limit
    return _model_semaphore


@dataclass(frozen=True)
class ItemService:
    item_repo: ItemRepository = field(default_factory=ItemRepository)
    moderation_result_repo: ModerationResultRepository = field(
        default_factory=ModerationResultRepository
    )

    async def predict(
        self,
        item_id: int,
        seller_id: int,
        is_verified_seller: bool,
        name: str,
        description: str,
        category: int,
        images_qty: int,
    ) -> bool:
        semaphore = _get_model_semaphore()
        if semaphore is not None:
            try:
                await asyncio.wait_for(
                    semaphore.acquire(), timeout=settings.MODEL_QUEUE_TIMEOUT_S
                )
            except TimeoutError:
                MODEL_REJECTED_TOTAL.inc()
                raise ModelOverloadedError('Модель перегружена') from None

        MODEL_IN_FLIGHT.inc()
        start = time.perf_counter()
        try:
            async with asyncio.timeout(settings.MODEL_TIMEOUT_S):
                if settings.MODEL_DELAY_MAX_S > 0:
                    await asyncio.sleep(
                        random.uniform(
                            settings.MODEL_DELAY_MIN_S, settings.MODEL_DELAY_MAX_S
                        )
                    )
                if (
                    settings.MODEL_FAILURE_RATE > 0
                    and random.random() < settings.MODEL_FAILURE_RATE
                ):
                    MODEL_PREDICTIONS_TOTAL.labels(result='error').inc()
                    raise ModelError('Simulated model failure')
                is_violation = is_verified_seller or images_qty > 0
                MODEL_PREDICTIONS_TOTAL.labels(
                    result='violation' if is_violation else 'ok'
                ).inc()
                return is_violation
        except TimeoutError:
            MODEL_PREDICTIONS_TOTAL.labels(result='timeout').inc()
            raise
        finally:
            MODEL_PREDICTION_DURATION_SECONDS.observe(time.perf_counter() - start)
            MODEL_IN_FLIGHT.dec()
            if semaphore is not None:
                semaphore.release()

    async def simple_predict(self, item_id: int) -> bool:

        item_with_seller = await self.item_repo.get_with_seller(item_id)
        return await self.predict(
            item_id=item_id,
            seller_id=item_with_seller.seller_id,
            is_verified_seller=item_with_seller.is_verified_seller,
            name=item_with_seller.name,
            description=item_with_seller.description,
            category=item_with_seller.category,
            images_qty=item_with_seller.images_qty,
        )

    async def async_predict(self, item_id: int) -> ModerationResultModel:

        return await self.moderation_result_repo.create_with_outbox(item_id)

    async def get_moderation_result(self, task_id: int) -> ModerationResultModel:

        return await self.moderation_result_repo.get(task_id)

    async def close_item(self, item_id: int) -> ItemModel:
        async with get_pg_connection() as connection, connection.transaction():
            closed_item = await self.item_repo.close(connection, item_id)
            deleted_task_ids = await self.moderation_result_repo.delete_by_item_id(
                connection, item_id
            )
        await self.item_repo.invalidate_cache(item_id)
        await self.moderation_result_repo.invalidate_cache(deleted_task_ids)
        return closed_item
