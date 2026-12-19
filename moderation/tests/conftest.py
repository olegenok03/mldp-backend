import asyncio
from collections.abc import Callable, Generator, Mapping
from typing import Any

import pytest
from dependencies import item_service
from errors import AccountNotFoundError, ItemNotFoundError
from fastapi.testclient import TestClient
from main import app
from models.moderation import AccountModel, ItemModel
from repositories.moderation import AccountRepository, ItemRepository


@pytest.fixture
def app_client() -> Generator[TestClient, None, None]:
    return TestClient(app)


@pytest.fixture
def account_repo() -> AccountRepository:
    return AccountRepository()


@pytest.fixture
def item_repo() -> ItemRepository:
    return ItemRepository()


@pytest.fixture(scope='function')
def valid_item_payload() -> Mapping[str, Any]:
    return {
        'seller_id': 1,
        'is_verified_seller': True,
        'item_id': 101,
        'name': 'Велосипед горный',
        'description': 'В отличном состоянии, почти новый',
        'category': 12,
        'images_qty': 3,
    }


@pytest.fixture
def make_account(
    account_repo: AccountRepository,
) -> Generator[Callable[..., AccountModel], None, None]:
    created_ids: list[int] = []

    def _create(
        first_name: str = 'Иван',
        last_name: str = 'Иванов',
        is_verified: bool = False,
        violations_qty: int = 0,
    ) -> AccountModel:
        account = asyncio.run(
            account_repo.create(
                first_name=first_name,
                last_name=last_name,
                is_verified=is_verified,
                violations_qty=violations_qty,
            )
        )
        created_ids.append(account.id)
        return account

    yield _create

    for account_id in reversed(created_ids):
        try:
            asyncio.run(account_repo.delete(account_id))
        except AccountNotFoundError:
            pass


@pytest.fixture
def make_item(
    item_repo: ItemRepository,
) -> Generator[Callable[..., ItemModel], None, None]:
    created_ids: list[int] = []

    def _create(
        seller_id: int,
        name: str = 'Велосипед горный',
        description: str = 'В отличном состоянии, почти новый',
        category: int = 12,
        images_qty: int = 3,
    ) -> ItemModel:
        item = asyncio.run(
            item_repo.create(
                seller_id=seller_id,
                name=name,
                description=description,
                category=category,
                images_qty=images_qty,
            )
        )
        created_ids.append(item.id)
        return item

    yield _create

    for item_id in reversed(created_ids):
        try:
            asyncio.run(item_repo.delete(item_id))
        except ItemNotFoundError:
            pass


@pytest.fixture
def broken_item_service() -> Generator[None, None, None]:
    class BrokenItemService:
        async def predict(self, **kwargs: Any) -> bool:
            raise RuntimeError('Database error')

        async def simple_predict(self, item_id: int) -> bool:
            raise RuntimeError('Database error')

    app.dependency_overrides[item_service] = lambda: BrokenItemService()
    yield
    app.dependency_overrides.clear()
