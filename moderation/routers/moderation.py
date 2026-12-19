from dependencies import ItemServiceDepend
from errors import ItemNotFoundError
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field


class CreateItemInDto(BaseModel):
    seller_id: int
    is_verified_seller: bool
    item_id: int
    name: str
    description: str
    category: int
    images_qty: int = Field(ge=0)


class SimplePredictInDto(BaseModel):
    item_id: int


router = APIRouter()


@router.post('/predict', response_model=bool, status_code=status.HTTP_200_OK)
async def predict(data: CreateItemInDto, item_service: ItemServiceDepend) -> bool:
    try:
        return await item_service.predict(**data.model_dump())
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail='Внутренняя ошибка сервера',
        ) from e


@router.post('/simple_predict', response_model=bool, status_code=status.HTTP_200_OK)
async def simple_predict(
    data: SimplePredictInDto, item_service: ItemServiceDepend
) -> bool:
    try:
        return await item_service.simple_predict(data.item_id)
    except ItemNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f'Объявления с id={data.item_id} не существует',
        ) from None
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail='Внутренняя ошибка сервера',
        ) from e
