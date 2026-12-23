# ДЗ-6
Сервис модерации объявлений с PostgreSQL, Redis-кэшем, Outbox, Kafka (Redpanda), ретраями, DLQ, cron-мониторингом, Prometheus/Grafana и нагрузочным тестированием k6

Локальное окружение (Python 3.12):

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

Поднятие окружения (PostgreSQL + Redis + Redpanda + Redpanda Console + Prometheus + Grafana):

```sh
docker compose up -d --wait
sh docker/redpanda/create_topics.sh
```

- Prometheus: http://localhost:9090
- Grafana: http://localhost:3000
- Redpanda Console: http://localhost:8080

Применение миграций:

```sh
pgmigrate -d db -t latest migrate
```

Запуск процессов (в отдельных терминалах):

```sh
# 1. HTTP API (`--host 0.0.0.0`, чтобы Prometheus в Docker мог достучаться до :8000)
fastapi dev --host 0.0.0.0

# 2. Outbox relay (перенос событий из PostgreSQL в Kafka, метрики на :8002)
python -m jobs.outbox_relay

# 3. Воркер модерации (метрики на :8001)
python -m jobs.moderation_worker

# 4. Наполнение БД и нагрузочный тест k6
python -m scripts.seed
MODEL_DELAY_MIN_S=0.05 MODEL_DELAY_MAX_S=0.3 fastapi dev --host 0.0.0.0
docker compose run --rm k6 run -e RATE=20 -e DURATION=1m /scripts/k6.js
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

## 5.3: Ответ на вопрос про закон Литтла

По закону Литтла ($L = \lambda \cdot W$) число одновременно занятых соединений пула равно произведению интенсивности запросов на время удержания соединения. Если держать соединение из пула всё время работы ML-модели (секунды вместо миллисекунд), даже небольшой RPS мгновенно исчерпает пул (`max_size=5`), и все остальные запросы (включая быстрые чтения и health-чеки) встанут в очередь и начнут отваливаться по `503`.

## 6: SLO и алерт

Описание SLO и расчёт error budget — в [SLO.md](SLO.md). Правило `SimplePredictErrorBudgetBurn` — в `observability/prometheus/alerts.yml`.

![Алерт SimplePredictErrorBudgetBurn в состоянии firing](docs/alert.png)

## 7: Нагрузочное тестирование

| `RATE` | Факт. RPS (запросов/мин) | p50 | p95 | p99 | Доля ошибок | Cache hit ratio |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 10.02 (601) | 192.01ms | 302.57ms | 305.46ms | 0.00% | 23.7% |
| 20 | 20.02 (1201) | 190.89ms | 302.7ms | 305.69ms | 0.00% | 54.0% |
| 50 | 50.00 (3000) | 175.18ms | 286.62ms | 305.74ms | 0.00% | 79.5% |
| 100 | 100.00 (6000) | 168.93ms | 285.45ms | 299.66ms | 0.00% | 94.6% |
| 200 | 199.00 (11940) | 181.66ms | 298.16ms | 422.66ms | 0.00% | 99.9% |
| 300 | 294.62 (17677) | 233.16ms | 1.36s | 2.18s | 2.14% | 97.7% |

- **Точка нарушения SLO и узкое место:** при `RATE=10..200` сервис укладывается в оба SLO (`p99 < 500 ms`, `5xx < 0.5%`), первый заметный рост задержки начинается на `RATE=200` (`p99 = 422.66ms`). На **`RATE=300`** оба SLO нарушены (`p99 = 2.18s`, доля ошибок `2.14%`). На графике Grafana видно, что сама модель остаётся в норме (`Model latency p99` ≈ `484–490 ms`, `Model timeouts & errors ratio` — нет данных), но `API in-flight` вырастает до `~300`, `API latency p95/p99` уходит к `2.5–3.0 s`, а `API 5xx ratio` подскакивает до `20–25%` — при этом в `cache_requests_total{result="error"}` накапливаются ошибки Redis (по `socket_timeout=200ms`), fallback-запросы идут в пул PostgreSQL (`PG_POOL_MAX=5`) и упираются в `PG_POOL_ACQUIRE_TIMEOUT_S=2.0s` (`503`).
- **Холодный vs тёплый кэш (`FLUSHALL`, `RATE=20`):**

| Прогон | Факт. RPS (запросов/мин) | p50 | p95 | p99 | Доля ошибок | Cache hit ratio |
|---:|---:|---:|---:|---:|---:|---:|
| Холодный | 20.02 (1201) | 189.87ms | 301.55ms | 304.01ms | 0.00% | 69.4% |
| Тёплый | 20.02 (1201) | 188ms | 298.12ms | 303.87ms | 0.00% | 88.0% |

Разница по `p50/p95/p99` на `RATE=20` минимальна (~2–3 мс), потому что кэшируется `get_with_seller` (убирает `JOIN` в PostgreSQL), а основную часть времени ответа по-прежнему занимает задержка модели (`MODEL_DELAY_MIN_S=0.05..0.3`). Основной эффект кэша при этом — разгрузка пула БД на высоком RPS.

- **Скриншот дашборда Grafana во время самого тяжёлого прогона (`RATE=300`):**

![Дашборд Grafana во время пикового прогона](docs/grafana_dashboard.png)

## Бонус 1: Bulkhead и load shedding (`RATE=300`, 1m)

Настройки: `MODEL_MAX_CONCURRENCY=50`, `MODEL_QUEUE_TIMEOUT_S=0.1` (при перегрузке — быстрый `503` с заголовком `Retry-After: 1`, метрики `model_in_flight` и `model_rejected_total`).

| Режим | Факт. RPS (запросов/мин) | p50 | p95 | p99 | Доля ошибок | Отклонено bulkhead (`503`) |
|---|---:|---:|---:|---:|---:|---:|
| Без ограничения (`MODEL_MAX_CONCURRENCY=0`) | 294.62 (17677) | 233.16ms | 1.36s | 2.18s | 2.14% | 0 |
| С bulkhead (`MODEL_MAX_CONCURRENCY=50`) | 296.93 (17922) | 219.87ms | 345.14ms | 400.38ms (успешные: 400.57ms) | 0.89% | 160 |

- **Эффект:** `p99` успешных запросов снизился с **`2.18s` до `400.57ms`** (более чем в 5 раз, снова укладывается в SLO `< 500 ms`), а доля ошибок упала с `2.14%` до `0.89%`. Все 160 ошибок — контролируемые отказы `503` от bulkhead (`model_rejected_total = 160`).
- **Восстановление после снятия нагрузки:** сразу после `RATE=300` значение `model_in_flight` обнулилось; контрольный прогон `RATE=20` (30s) прошёл без единого сбоя — `601/601` (`0.00%` ошибок), `p(50) = 184.63ms`, `p(95) = 297.54ms`, `p(99) = 303.3ms`, `max = 306.63ms`.

## Бонус 2: Сквозной `trace_id`

`TraceIdMiddleware` берёт `trace_id` из `X-Request-ID` (или генерирует UUID), кладёт его в `contextvars` и возвращает в заголовке ответа. `trace_id` сохраняется в колонке `outbox.trace_id` (`V004__outbox_trace_id.sql`), передаётся в Kafka-заголовке `trace_id` и подхватывается воркером. Все три процесса пишут структурированные JSON-логи в stdout и в `logs/{api,relay,worker}.jsonl`; в метрики Prometheus `trace_id` не попадает.

Пример вызова `/async_predict` с `X-Request-ID: demo-trace-hw6-001` (ответ `200`, `X-Request-ID: demo-trace-hw6-001`, `{"task_id":155,"status":"pending"}`):

```json
// logs/api.jsonl
{"timestamp": "2026-12-23T05:49:47.582876+00:00", "level": "INFO", "logger": "routers.moderation", "trace_id": "demo-trace-hw6-001", "message": "Создана задача модерации task_id=155 для item_id=207"}

// logs/relay.jsonl
{"timestamp": "2026-12-23T05:49:48.320509+00:00", "level": "INFO", "logger": "outbox_relay", "trace_id": "demo-trace-hw6-001", "message": "Опубликовано событие event_id=f2ec18b0-846f-4bcd-b26d-d02302c1cb26 в topic=moderation.requests key=207"}

// logs/worker.jsonl
{"timestamp": "2026-12-23T05:49:48.316415+00:00", "level": "INFO", "logger": "moderation_worker", "trace_id": "demo-trace-hw6-001", "message": "Получено сообщение: partition=0 offset=0 key=207"}
{"timestamp": "2026-12-23T05:49:48.436935+00:00", "level": "INFO", "logger": "moderation_worker", "trace_id": "demo-trace-hw6-001", "message": "Обработано: f2ec18b0-846f-4bcd-b26d-d02302c1cb26 (новое=True)"}
```

# ДЗ-4
## 8: BackgroundTasks

Если сервис перезапустится сразу после отправки HTTP-ответа (до завершения `BackgroundTasks`), аудит-запись потеряется безвозвратно, так как фоновые задачи FastAPI хранятся только в оперативной памяти процесса API. Для задач модерации `BackgroundTasks` не подходит: они не должны теряться при рестарте или сбое брокера, поэтому используется связка **Transactional Outbox + Kafka** с гарантией доставки `at-least-once`.

## Бонус 2: масштабирование воркеров

### Сохранится ли порядок обработки задач одного объявления при трёх воркерах?

**Да, сохранится.** В `outbox` в качестве ключа сообщения Kafka используется `str(item_id)`. При неизменном числе партиций (у нас их 3) Kafka гарантирует, что все события с одинаковым ключом попадают в одну и ту же партицию. Внутри одной consumer group (у нас это `moderation-worker`) каждую партицию в конкретный момент времени читает не более одного воркера, поэтому при запуске трёх воркеров партиции распределяются по одной на каждого, а задачи одного объявления обрабатываются строго последовательно (FIFO за счёт монотонности offset и механизма коммитов) даже при падении отдельных воркеров.

### Распределение партиций в Redpanda Console

![Распределение партиций в Redpanda Console](docs/consumer_groups.png)
