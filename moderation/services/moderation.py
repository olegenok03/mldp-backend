from dataclasses import dataclass, field

from repositories.moderation import ItemRepository


@dataclass(frozen=True)
class ItemService:
    item_repo: ItemRepository = field(default_factory=ItemRepository)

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
