"""Наполняет БД тестовыми продавцами и 1000 объявлениями для нагрузочного теста k6.

Запуск из папки moderation:
    python -m scripts.seed
"""

import asyncio
import json
from pathlib import Path

from clients.postgres import get_pg_connection, postgres_lifespan

ACCOUNTS_COUNT = 10
ITEMS_COUNT = 1000
IDS_FILE = Path(__file__).resolve().parent.parent / 'load' / 'item_ids.json'


async def seed() -> None:
    async with postgres_lifespan(), get_pg_connection() as connection:
        account_ids: list[int] = []
        for i in range(ACCOUNTS_COUNT):
            account_id = await connection.fetchval(
                """
                INSERT INTO account (first_name, last_name, is_verified, violations_qty)
                VALUES ($1::TEXT, $2::TEXT, $3::BOOLEAN, 0)
                RETURNING id
                """,
                f'SeedUser{i}',
                'LoadTest',
                i % 2 == 0,
            )
            account_ids.append(int(account_id))

        item_ids: list[int] = []
        for i in range(ITEMS_COUNT):
            seller_id = account_ids[i % len(account_ids)]
            item_id = await connection.fetchval(
                """
                INSERT INTO item (name, description, category, images_qty, seller_id)
                VALUES ($1::TEXT, $2::TEXT, $3::INTEGER, $4::INTEGER, $5::INTEGER)
                RETURNING id
                """,
                f'Item {i}',
                f'Load test item description {i}',
                i % 10,
                i % 5,
                seller_id,
            )
            item_ids.append(int(item_id))

    IDS_FILE.parent.mkdir(exist_ok=True)
    IDS_FILE.write_text(json.dumps(item_ids), encoding='utf-8')
    print(f'Создано {len(account_ids)} аккаунтов и {len(item_ids)} объявлений.')
    print(f'ID сохранены в {IDS_FILE} (range: {item_ids[0]}..{item_ids[-1]})')


if __name__ == '__main__':
    asyncio.run(seed())
