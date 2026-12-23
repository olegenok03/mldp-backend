import asyncio
from collections.abc import Callable, Mapping
from http import HTTPStatus
from typing import Any

import pytest
from errors import AccountNotFoundError, ItemNotFoundError
from fastapi.testclient import TestClient
from models.moderation import AccountModel, ItemModel
from repositories.accounts import AccountRepository
from repositories.items import ItemRepository

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ('is_verified_seller', 'images_qty'),
    [
        (True, 0),
        (True, 3),
        (False, 1),
        (False, 5),
    ],
)
def test_predict_positive_results(
    app_client: TestClient,
    valid_item_payload: Mapping[str, Any],
    is_verified_seller: bool,
    images_qty: int,
):
    payload = dict(
        valid_item_payload,
        is_verified_seller=is_verified_seller,
        images_qty=images_qty,
    )

    response = app_client.post('/predict', json=payload)

    assert response.status_code == HTTPStatus.OK
    assert response.json() is True


@pytest.mark.parametrize(
    ('is_verified_seller', 'images_qty'),
    [
        (False, 0),
    ],
)
def test_predict_negative_results(
    app_client: TestClient,
    valid_item_payload: Mapping[str, Any],
    is_verified_seller: bool,
    images_qty: int,
):
    payload = dict(
        valid_item_payload,
        is_verified_seller=is_verified_seller,
        images_qty=images_qty,
    )

    response = app_client.post('/predict', json=payload)

    assert response.status_code == HTTPStatus.OK
    assert response.json() is False


@pytest.mark.parametrize(
    'missing_field',
    [
        'seller_id',
        'is_verified_seller',
        'item_id',
        'name',
        'description',
        'category',
        'images_qty',
    ],
)
def test_predict_validation_missing_required_fields(
    app_client: TestClient,
    valid_item_payload: Mapping[str, Any],
    missing_field: str,
):
    payload = dict(valid_item_payload)
    del payload[missing_field]

    response = app_client.post('/predict', json=payload)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


@pytest.mark.parametrize(
    ('field', 'invalid_value'),
    [
        ('seller_id', 'not_an_int'),
        ('item_id', 'not_a_number'),
        ('is_verified_seller', 'neither_true_nor_false'),
        ('category', 'electronic'),
        ('images_qty', 'five_photos'),
        ('seller_id', 12.34),
        ('images_qty', 2.5),
        ('name', ['invalid', 'list']),
        ('description', {'key': 'value'}),
        ('is_verified_seller', [True, False]),
        ('item_id', [101, 102]),
        ('images_qty', -1),
    ],
)
def test_predict_validation_invalid_types(
    app_client: TestClient,
    valid_item_payload: Mapping[str, Any],
    field: str,
    invalid_value: Any,
):
    payload = dict(valid_item_payload, **{field: invalid_value})

    response = app_client.post('/predict', json=payload)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


def test_predict_internal_server_error_500(
    app_client: TestClient,
    valid_item_payload: Mapping[str, Any],
    broken_item_service: None,
):
    response = app_client.post('/predict', json=valid_item_payload)

    assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    assert response.json() == {'detail': 'Внутренняя ошибка сервера'}


def test_create_account_and_item_in_db(
    app_client: TestClient,
    account_repo: AccountRepository,
    item_repo: ItemRepository,
    make_account: Callable[..., AccountModel],
    make_item: Callable[..., ItemModel],
):
    account = make_account(
        first_name='Анна',
        last_name='Петрова',
        is_verified=True,
        violations_qty=2,
    )
    fetched_account = asyncio.run(account_repo.get(account.id))
    assert fetched_account == account

    item = make_item(
        seller_id=account.id,
        name='Ноутбук',
        description='Игровой ноутбук',
        category=5,
        images_qty=4,
    )
    fetched_item = asyncio.run(item_repo.get(item.id))
    assert fetched_item == item

    assert app_client.portal is not None
    item_with_seller = app_client.portal.call(item_repo.get_with_seller, item.id)
    assert item_with_seller.id == item.id
    assert item_with_seller.seller_id == account.id
    assert item_with_seller.is_verified_seller is True
    assert item_with_seller.images_qty == 4


def test_account_and_item_not_found_in_db(
    account_repo: AccountRepository,
    item_repo: ItemRepository,
):
    with pytest.raises(AccountNotFoundError):
        asyncio.run(account_repo.get(999_999_999))

    with pytest.raises(ItemNotFoundError):
        asyncio.run(item_repo.get(999_999_999))


@pytest.mark.parametrize(
    ('is_verified', 'images_qty'),
    [
        (True, 0),
        (True, 3),
        (False, 1),
        (False, 5),
    ],
)
def test_simple_predict_positive_results(
    app_client: TestClient,
    make_account: Callable[..., AccountModel],
    make_item: Callable[..., ItemModel],
    is_verified: bool,
    images_qty: int,
):
    account = make_account(is_verified=is_verified)
    item = make_item(seller_id=account.id, images_qty=images_qty)

    response = app_client.post('/simple_predict', json={'item_id': item.id})

    assert response.status_code == HTTPStatus.OK
    assert response.json() is True


def test_simple_predict_negative_result(
    app_client: TestClient,
    make_account: Callable[..., AccountModel],
    make_item: Callable[..., ItemModel],
):
    account = make_account(is_verified=False)
    item = make_item(seller_id=account.id, images_qty=0)

    response = app_client.post('/simple_predict', json={'item_id': item.id})

    assert response.status_code == HTTPStatus.OK
    assert response.json() is False


def test_simple_predict_item_not_found(app_client: TestClient):
    response = app_client.post('/simple_predict', json={'item_id': 999_999_999})

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json() == {'detail': 'Объявления с id=999999999 не существует'}


@pytest.mark.parametrize(
    'payload',
    [
        {},
        {'item_id': 'not_an_int'},
        {'item_id': 12.34},
        {'item_id': [1, 2]},
        {'item_id': None},
    ],
)
def test_simple_predict_validation(app_client: TestClient, payload: Mapping[str, Any]):
    response = app_client.post('/simple_predict', json=payload)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


def test_simple_predict_internal_server_error_500(
    app_client: TestClient,
    broken_item_service: None,
):
    response = app_client.post('/simple_predict', json={'item_id': 1})

    assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    assert response.json() == {'detail': 'Внутренняя ошибка сервера'}
