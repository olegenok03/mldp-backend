from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, Field


class ModerationStatus(StrEnum):
    PENDING = 'pending'
    COMPLETED = 'completed'
    FAILED = 'failed'


class AccountModel(BaseModel):
    id: int = Field(gt=0)
    first_name: str
    last_name: str
    is_verified: bool
    violations_qty: int = Field(ge=0)


class ItemModel(BaseModel):
    id: int = Field(gt=0)
    name: str
    description: str
    category: int
    images_qty: int = Field(ge=0)
    seller_id: int = Field(gt=0)
    is_closed: bool = False


class ItemWithSellerModel(ItemModel):
    is_verified_seller: bool


class ModerationResultModel(BaseModel):
    id: int = Field(gt=0)
    item_id: int = Field(gt=0)
    status: ModerationStatus
    is_violation: bool | None
    error_message: str | None
    created_at: AwareDatetime
    processed_at: AwareDatetime | None
