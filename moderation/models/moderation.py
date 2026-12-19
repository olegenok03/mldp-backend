from pydantic import BaseModel, Field


class AccountModel(BaseModel):
    id: int
    first_name: str
    last_name: str
    is_verified: bool
    violations_qty: int = Field(ge=0)


class ItemModel(BaseModel):
    id: int
    name: str
    description: str
    category: int
    images_qty: int = Field(ge=0)
    seller_id: int


class ItemWithSellerModel(ItemModel):
    is_verified_seller: bool
