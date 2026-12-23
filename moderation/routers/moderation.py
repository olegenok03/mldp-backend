import logging
from typing import Annotated

from clients.audit import log_prediction
from dependencies import ItemServiceDepend
from errors import (
    DatabaseUnavailableError,
    ItemNotFoundError,
    ModelOverloadedError,
    ModerationResultNotFoundError,
)
from fastapi import APIRouter, BackgroundTasks, HTTPException, Path, status
from models.moderation import ModerationStatus
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class CreateItemInDto(BaseModel):
    seller_id: int = Field(gt=0)
    is_verified_seller: bool
    item_id: int = Field(gt=0)
    name: str
    description: str
    category: int
    images_qty: int = Field(ge=0)


class SimplePredictInDto(BaseModel):
    item_id: int = Field(gt=0)


class AsyncPredictOutDto(BaseModel):
    task_id: int = Field(gt=0)
    status: ModerationStatus


class ModerationResultOutDto(BaseModel):
    task_id: int = Field(gt=0)
    status: ModerationStatus
    is_violation: bool | None
    error_message: str | None


class CloseItemOutDto(BaseModel):
    item_id: int = Field(gt=0)
    is_closed: bool


router = APIRouter()


@router.post('/predict', response_model=bool, status_code=status.HTTP_200_OK)
async def predict(
    data: CreateItemInDto,
    item_service: ItemServiceDepend,
    background_tasks: BackgroundTasks,
) -> bool:
    try:
        result = await item_service.predict(**data.model_dump())
    except ModelOverloadedError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='Модель перегружена; повторите позже или используйте /async_predict',
            headers={'Retry-After': '1'},
        ) from None
    except TimeoutError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='Модель не успела ответить; попробуйте /async_predict',
        ) from None
    except DatabaseUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='База данных временно недоступна',
        ) from None
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail='Внутренняя ошибка сервера',
        ) from e

    background_tasks.add_task(log_prediction, data.item_id, result, '/predict')
    return result


@router.post('/simple_predict', response_model=bool, status_code=status.HTTP_200_OK)
async def simple_predict(
    data: SimplePredictInDto,
    item_service: ItemServiceDepend,
    background_tasks: BackgroundTasks,
) -> bool:
    try:
        result = await item_service.simple_predict(data.item_id)
    except ItemNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f'Объявления с id={data.item_id} не существует',
        ) from None
    except ModelOverloadedError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='Модель перегружена; повторите позже или используйте /async_predict',
            headers={'Retry-After': '1'},
        ) from None
    except TimeoutError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='Модель не успела ответить; попробуйте /async_predict',
        ) from None
    except DatabaseUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='База данных временно недоступна',
        ) from None
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail='Внутренняя ошибка сервера',
        ) from e

    background_tasks.add_task(log_prediction, data.item_id, result, '/simple_predict')
    return result


@router.post(
    '/async_predict', response_model=AsyncPredictOutDto, status_code=status.HTTP_200_OK
)
async def async_predict(
    data: SimplePredictInDto, item_service: ItemServiceDepend
) -> AsyncPredictOutDto:
    try:
        moderation_result = await item_service.async_predict(data.item_id)
        logger.info(
            'Создана задача модерации task_id=%s для item_id=%s',
            moderation_result.id,
            data.item_id,
        )
        return AsyncPredictOutDto(
            task_id=moderation_result.id,
            status=moderation_result.status,
        )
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


@router.get(
    '/moderation_result/{task_id}',
    response_model=ModerationResultOutDto,
    status_code=status.HTTP_200_OK,
)
async def get_moderation_result(
    task_id: Annotated[int, Path(gt=0)],
    item_service: ItemServiceDepend,
) -> ModerationResultOutDto:
    try:
        moderation_result = await item_service.get_moderation_result(task_id)
        return ModerationResultOutDto(
            task_id=moderation_result.id,
            status=moderation_result.status,
            is_violation=moderation_result.is_violation,
            error_message=moderation_result.error_message,
        )
    except ModerationResultNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f'Заявки на модерацию с id={task_id} не существует',
        ) from None
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail='Внутренняя ошибка сервера',
        ) from e


@router.post(
    '/close',
    response_model=CloseItemOutDto,
    status_code=status.HTTP_200_OK,
)
async def close_item(
    data: SimplePredictInDto,
    item_service: ItemServiceDepend,
) -> CloseItemOutDto:
    try:
        item = await item_service.close_item(data.item_id)
        return CloseItemOutDto(item_id=item.id, is_closed=item.is_closed)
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
