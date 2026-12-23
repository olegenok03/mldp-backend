from dataclasses import dataclass, field

from models.moderation import ModerationResultModel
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
