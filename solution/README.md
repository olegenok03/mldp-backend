# Итоговый проект: сервис модерации объявлений

Backend-сервис модерации объявлений на FastAPI с PostgreSQL, Redis-кэшем, Transactional Outbox, Kafka (Redpanda), ретраями, DLQ, cron-задачами, Prometheus/Grafana, алертингом по burn rate, нагрузочным тестированием `k6`, Bulkhead (load shedding) и сквозной трассировкой `trace_id`.

> Исходный код сервиса находится в каталоге [`../moderation/`](../moderation/). В этой папке собраны материалы для проверки итогового проекта.

## Документация

- [Нагрузочное тестирование и Bulkhead](docs/load_testing.md) — таблицы `k6`, cold vs warm, узкое место, скриншот Grafana, сравнение с bulkhead и восстановление.
- [Мониторинг, алертинг и сквозной `trace_id`](docs/monitoring_and_tracing.md) — проверка `/metrics`, `/health/*`, Prometheus alerts (`alert.png`), Grafana и логи `/async_predict` из API/relay/worker.
- [Архитектурные заметки](docs/architecture_notes.md) — закон Литтла, `BackgroundTasks` vs Outbox, масштабирование воркеров (`consumer_groups.png`).
- [SLO и error budget](SLO.md) — SLI в PromQL, цели доступности/задержки и расчёт бюджета.

## 1. Настройка и запуск окружения

Все команды ниже выполняются из каталога `moderation/`.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

Поднятие инфраструктуры (`PostgreSQL`, `Redis`, `Redpanda`, `Redpanda Console`, `Prometheus`, `Grafana`):

```sh
docker compose up -d --wait
sh docker/redpanda/create_topics.sh
```

Веб-интерфейсы:
- Prometheus: http://localhost:9090
- Grafana: http://localhost:3000
- Redpanda Console: http://localhost:8080

Применение миграций (`V001`–`V004`):

```sh
pgmigrate -d db -t latest migrate
```

## 2. Запуск сервисов и фоновых процессов

Каждый процесс запускается в отдельном терминале из `moderation/`:

```sh
# 1. HTTP API (--host 0.0.0.0 нужен, чтобы Prometheus в Docker дотянулся до :8000)
# Для нагрузочных тестов на Windows запускайте через uvicorn без --reload:
uvicorn main:app --host 0.0.0.0 --port 8000
# Для локальной разработки:
fastapi dev --host 0.0.0.0

# 2. Outbox relay (перенос событий из PostgreSQL в Kafka, метрики на :8002)
python -m jobs.outbox_relay

# 3. Воркер модерации (метрики на :8001; можно запустить несколько в одной consumer group)
python -m jobs.moderation_worker
```

## 3. Запуск cron-задач

Пример расписания находится в `moderation/jobs/crontab.example`:

```cron
*/5 * * * * cd /ABSOLUTE/PATH/TO/moderation && .venv/bin/python -m jobs.moderation_monitor >> /ABSOLUTE/PATH/TO/moderation/logs/cron.log 2>&1
0 3 * * * cd /ABSOLUTE/PATH/TO/moderation && .venv/bin/python -m jobs.outbox_cleanup >> /ABSOLUTE/PATH/TO/moderation/logs/cron.log 2>&1
```

Ручной запуск:

```sh
# Мониторинг зависших и необработанных задач
python -m jobs.moderation_monitor

# Очистка старых записей outbox и processed_events (под pg_try_advisory_lock)
python -m jobs.outbox_cleanup
```

## 4. Запуск тестов

```sh
# Только unit-тесты (не требуют PostgreSQL, Redis и Kafka)
pytest -m "not integration"

# Только интеграционные тесты (нужны запущенные PostgreSQL и Redis и применённые миграции)
pytest -m integration

# Все тесты сразу (87 тестов: 23 unit + 64 integration)
python -m pytest
```

## 5. Нагрузочное тестирование (`k6`)

```sh
# 1. Заполнить БД 10 продавцами и 1000 объявлений (создаёт load/item_ids.json)
python -m scripts.seed

# 2. Запустить API в режиме замера сервиса
MODEL_DELAY_MIN_S=0.05 MODEL_DELAY_MAX_S=0.3 uvicorn main:app --host 0.0.0.0 --port 8000

# 3. Запустить k6 (open model: constant-arrival-rate)
docker compose run --rm k6 run -e RATE=20 -e DURATION=1m /scripts/k6.js
```

Для проверки Bulkhead задайте `MODEL_MAX_CONCURRENCY=50` и `MODEL_QUEUE_TIMEOUT_S=0.1`. Подробные результаты — в [docs/load_testing.md](docs/load_testing.md).

## 6. Проверка работы мониторинга

Подробный чеклист — в [docs/monitoring_and_tracing.md](docs/monitoring_and_tracing.md). Кратко:
- `GET http://localhost:8000/metrics` — метрики API (и `:8001` для воркера, `:8002` для relay);
- `GET http://localhost:8000/health/live` и `GET http://localhost:8000/health/ready`;
- `http://localhost:9090/targets` и `http://localhost:9090/alerts` (алерт `SimplePredictErrorBudgetBurn`);
- `http://localhost:3000` — преднастроенный дашборд Grafana.
