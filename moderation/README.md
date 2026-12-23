# ДЗ-5
Сервис модерации объявлений с PostgreSQL, Redis-кэшем, Outbox, Kafka (Redpanda), ретраями, DLQ и cron-мониторингом

Локальное окружение (Python 3.12):

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

Поднятие окружения (PostgreSQL + Redis + Redpanda + Redpanda Console):

```sh
docker compose up -d --wait
sh docker/redpanda/create_topics.sh
```

Применение миграций:

```sh
pgmigrate -d db -t latest migrate
```

Запуск процессов (в отдельных терминалах):

```sh
# 1. HTTP API
fastapi dev

# 2. Outbox relay (перенос событий из PostgreSQL в Kafka)
python -m jobs.outbox_relay

# 3. Воркер модерации
python -m jobs.moderation_worker
```

Мониторинг по расписанию (пример для cron в `jobs/crontab.example`):

```sh
python -m jobs.moderation_monitor
```

Запуск тестов:

```sh
# Все тесты (при запущенных PostgreSQL и Redis и применённых миграциях)
python -m pytest

# Только интеграционные тесты
pytest -m integration

# Только юнит-тесты (без контейнеров)
pytest -m "not integration"
```

# ДЗ-4
## Ответ на вопрос из пункта 8 (BackgroundTasks)

Если сервис перезапустится сразу после отправки HTTP-ответа (до завершения `BackgroundTasks`), аудит-запись потеряется безвозвратно, так как фоновые задачи FastAPI хранятся только в оперативной памяти процесса API. Для задач модерации `BackgroundTasks` не подходит: они не должны теряться при рестарте или сбое брокера, поэтому используется связка **Transactional Outbox + Kafka** с гарантией доставки `at-least-once`.

## Бонус 2: масштабирование воркеров

### Сохранится ли порядок обработки задач одного объявления при трёх воркерах?

**Да, сохранится.** В `outbox` в качестве ключа сообщения Kafka используется `str(item_id)`. При неизменном числе партиций (у нас их 3) Kafka гарантирует, что все события с одинаковым ключом попадают в одну и ту же партицию. Внутри одной consumer group (у нас это `moderation-worker`) каждую партицию в конкретный момент времени читает не более одного воркера, поэтому при запуске трёх воркеров партиции распределяются по одной на каждого, а задачи одного объявления обрабатываются строго последовательно (FIFO за счёт монотонности offset и механизма коммитов) даже при падении отдельных воркеров.

### Распределение партиций в Redpanda Console

![Распределение партиций в Redpanda Console](docs/consumer_groups.png)
