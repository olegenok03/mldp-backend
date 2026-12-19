# ДЗ-3
Сервис модерации объявлений с PostgreSQL

Локальное окружение (Python 3.12):

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

Запуск PostgreSQL:

```sh
docker compose up -d
```

Применение миграций:

```sh
pgmigrate -d db -t latest migrate
```

Запуск сервиса:

```sh
fastapi dev
```

Запуск тестов:

```sh
python -m pytest
```
