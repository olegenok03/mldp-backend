import os

os.environ.setdefault('MODEL_DELAY_MIN_S', '0')
os.environ.setdefault('MODEL_DELAY_MAX_S', '0')

import asyncio
import contextlib
from collections.abc import Callable, Generator, Mapping
from pathlib import Path
from typing import Any

import clients.audit
import pytest
from clients.postgres import get_pg_connection
from dependencies import item_service
from errors import AccountNotFoundError, ItemNotFoundError
from fastapi.testclient import TestClient
from main import app
from models.moderation import AccountModel, ItemModel
from repositories.accounts import AccountRepository
from repositories.items import ItemRepository
from repositories.moderation_results import ModerationResultRepository


@pytest.fixture
def app_client() -> Generator[TestClient, None, None]:
    with TestClient(app) as client:
        yield client


@pytest.fixture
def account_repo() -> AccountRepository:
    return AccountRepository()


@pytest.fixture
def item_repo(app_client: TestClient) -> ItemRepository:
    return ItemRepository()


@pytest.fixture
def moderation_result_repo(app_client: TestClient) -> ModerationResultRepository:
    return ModerationResultRepository()


@pytest.fixture(autouse=True)
def isolated_audit_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    log_file = tmp_path / 'predictions.jsonl'
    monkeypatch.setattr(clients.audit, 'LOGS_DIR', tmp_path, raising=False)
    monkeypatch.setattr(clients.audit.settings, 'LOGS_DIR', tmp_path)
    monkeypatch.setattr(clients.audit, 'AUDIT_LOG_FILE', log_file)
    return log_file


@pytest.fixture
def cleanup_moderation_data() -> Generator[list[tuple[int, str | None]], None, None]:
    tracked: list[tuple[int, str | None]] = []
    yield tracked

    async def _cleanup() -> None:
        async with get_pg_connection() as connection:
            for item_id, event_id in tracked:
                if event_id is not None:
                    await connection.execute(
                        'DELETE FROM processed_events WHERE event_id = $1::UUID',
                        event_id,
                    )
                await connection.execute(
                    'DELETE FROM outbox WHERE key = $1::TEXT',
                    str(item_id),
                )
                await connection.execute(
                    'DELETE FROM moderation_results WHERE item_id = $1::INTEGER',
                    item_id,
                )

    if tracked:
        asyncio.run(_cleanup())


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
        with contextlib.suppress(AccountNotFoundError):
            asyncio.run(account_repo.delete(account_id))


@pytest.fixture
def make_item(
    app_client: TestClient,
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

    assert app_client.portal is not None
    for item_id in reversed(created_ids):
        with contextlib.suppress(ItemNotFoundError):
            app_client.portal.call(item_repo.delete, item_id)


@pytest.fixture
def broken_item_service() -> Generator[None, None, None]:
    class BrokenItemService:
        async def predict(self, **kwargs: Any) -> bool:
            raise RuntimeError('Database error')

        async def simple_predict(self, item_id: int) -> bool:
            raise RuntimeError('Database error')

        async def async_predict(self, item_id: int) -> Any:
            raise RuntimeError('Database error')

        async def get_moderation_result(self, task_id: int) -> Any:
            raise RuntimeError('Database error')

        async def close_item(self, item_id: int) -> Any:
            raise RuntimeError('Database error')

    app.dependency_overrides[item_service] = lambda: BrokenItemService()
    yield
    app.dependency_overrides.clear()
