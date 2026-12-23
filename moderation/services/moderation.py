import asyncio
import random
from dataclasses import dataclass, field

import settings
from clients.postgres import get_pg_connection
from models.moderation import ItemModel, ModerationResultModel
from repositories.items import ItemRepository
from repositories.moderation_results import ModerationResultRepository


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
        if settings.MODEL_DELAY_MAX_S > 0:
            await asyncio.sleep(
                random.uniform(settings.MODEL_DELAY_MIN_S, settings.MODEL_DELAY_MAX_S)
            )
        return is_verified_seller or images_qty > 0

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
        await self.moderation_result_repo.invalidate_cache(deleted_task_ids)
        return closed_item
