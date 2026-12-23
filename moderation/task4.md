## Цель этого ДЗ

Вынести модерацию объявлений в фон: API быстро принимает запрос, а предсказание делает отдельный воркер. Закрепить на практике то, что разбирали на лекции и семинаре: Outbox, Kafka, at-least-once, идемпотентность, ретраи с backoff, DLQ, BackgroundTasks и задачи по расписанию (cron).

Обратите внимание, что ДЗ состоит из **основной части**, за которую вы можете получить максимум 10 баллов, а также двух **бонусных заданий**, которые дают 6 баллов.

## Сетап

Продолжаем работу над сервисом модерации из предыдущих ДЗ. Представим, что вместо наивного правила у нас скоро появится настоящая ML-модель, и предсказание будет идти несколько секунд. Держать клиента всё это время на HTTP-запросе нельзя. Поэтому добавим асинхронный сценарий:

1. Клиент вызывает `POST /async_predict` с `item_id`. Сервис создаёт задачу на модерацию и сразу отвечает её идентификатором.
2. Событие о новой задаче через таблицу `outbox` и relay попадает в Kafka.
3. Воркер читает событие, делает предсказание (той же логикой, что `/simple_predict`) и сохраняет результат в БД.
4. Клиент узнаёт результат через `GET /moderation_result/{task_id}`.

Ручки `/predict` и `/simple_predict` остаются и продолжают работать как раньше.

Kafka поднимаем так же, как на семинаре: через Redpanda, Kafka-совместимый брокер. Работаем с ним через библиотеку `aiokafka`.

[Код семинара](https://github.com/dalegorov-study/auth/pull/new/lesson_5) (ветка `lesson_5`, папка `jobs/`) можно и нужно использовать как образец.

## Что вам нужно сделать

### 1. Добавьте Kafka в docker-compose

Добавьте в `docker-compose.yml` из ДЗ3 два сервиса:

```yaml
  redpanda:
    image: redpandadata/redpanda:v24.2.7
    command:
      - redpanda
      - start
      - --overprovisioned
      - --smp
      - "1"
      - --memory
      - 1G
      - --reserve-memory
      - 0M
      - --node-id
      - "0"
      - --check=false
      - --kafka-addr
      - PLAINTEXT://0.0.0.0:29092,OUTSIDE://0.0.0.0:9092
      - --advertise-kafka-addr
      - PLAINTEXT://redpanda:29092,OUTSIDE://localhost:9092
    ports:
      - "9092:9092"
    volumes:
      - redpanda_data:/var/lib/redpanda/data
    healthcheck:
      test: ["CMD-SHELL", "rpk cluster health | grep -E 'Healthy:.+true'"]
      interval: 3s
      timeout: 5s
      retries: 20

  redpanda-console:
    image: redpandadata/console:v2.7.2
    depends_on:
      redpanda:
        condition: service_healthy
    environment:
      KAFKA_BROKERS: redpanda:29092
    ports:
      - "8080:8080"
```

- И не забудьте добавить `redpanda_data:` в секцию `volumes`.
- Поднимайте зависимости командой:

  ```bash
  docker compose up -d --wait
  ```

- Создайте скрипт `docker/redpanda/create_topics.sh`, который создаёт два топика:
  - `moderation.requests` — 3 партиции, сюда идут задачи на модерацию
  - `moderation.requests.dlq` — 1 партиция, сюда уходят сообщения, которые не удалось обработать

  ```sh
  docker compose exec -T redpanda rpk topic create moderation.requests -p 3 || true
  docker compose exec -T redpanda rpk topic create moderation.requests.dlq -p 1 || true
  ```

Redpanda Console будет доступна на http://localhost:8080.

### 2. Установите Python-пакеты, необходимые для работы

```bash
pip install aiokafka
```

Не забудьте добавить пакет в `requirements.txt`.

### 3. Опишите и примените миграцию

Добавьте новую миграцию (например, `V002__moderation_tasks.sql`) с тремя таблицами:

- задачи модерации `moderation_results`
  - `id: int` — идентификатор задачи (`task_id`)
  - `item_id: int` — ссылка на объявление
  - `status: str` — `pending`, `completed` или `failed`
  - `is_violation: bool | null` — результат предсказания, пока задача не завершена — `null`
  - `error_message: str | null` — причина ошибки, если задача упала
  - `created_at: timestamp`
  - `processed_at: timestamp | null`
- outbox `outbox` — такая же, как на семинаре: `event_id` (уникальный), `topic`, `key`, `payload` (JSONB), `created_at`, `published_at`
- обработанные события `processed_events` — `event_id` (первичный ключ), `processed_at`

Миграция запускается командой:

```bash
pgmigrate -d db -t latest migrate
```

### 4. Опишите обработчик POST /async_predict

- Принимает тело `{"item_id": int}` с той же валидацией, что у `/simple_predict`
- Если объявления нет — 404
- В **одной транзакции** создаёт строку в `moderation_results` со статусом `pending` и событие в `outbox`:
  - topic: `moderation.requests`
  - key: `item_id` (строкой) — чтобы все задачи одного объявления попадали в одну партицию
  - payload: `{"event_id": ..., "task_id": ..., "item_id": ..., "created_at": ...}`
- Сразу возвращает `{"task_id": int, "status": "pending"}`

**Обработчик не должен сам ходить в Kafka и не должен дожидаться предсказания.**

### 5. Опишите обработчик GET /moderation_result/{task_id}

- Возвращает `{"task_id": int, "status": str, "is_violation": bool | null, "error_message": str | null}`
- Если задачи нет — 404
- Провалидируйте `task_id` так же, как `item_id`

### 6. Реализуйте relay: jobs/outbox_relay.py

Процесс, который в цикле читает неотправленные строки из `outbox` и публикует их в Kafka.

- Строки выбираются через `FOR UPDATE SKIP LOCKED`, чтобы несколько relay не отправляли одно и то же
- После успешной отправки строка помечается `published_at = now()` в той же транзакции
- Если Kafka недоступна, relay не падает: пишет в лог и пробует снова

**Запуск:** `python -m jobs.outbox_relay`

### 7. Реализуйте воркер: jobs/moderation_worker.py

Consumer группы `moderation-worker`, который читает `moderation.requests` и выполняет предсказание.

#### 7.1. At-least-once

Автокоммит offset выключен, offset коммитится только после того, как сообщение обработано (или отправлено в DLQ).

#### 7.2. Идемпотентность

Relay может отправить событие повторно, значит воркер обязан переживать дубли.

- В одной транзакции: вставка `event_id` в `processed_events` с `ON CONFLICT DO NOTHING RETURNING event_id` и сохранение результата в `moderation_results`
- Если `event_id` уже был — это дубль, предсказание повторно не выполняется, в лог пишется сообщение о пропуске.

#### 7.3. Ретраи для временных ошибок

**Опишите два исключения:**

- `TemporaryModerationError` — временная ошибка (недоступна БД, таймаут модели). Её повторяем
- `PermanentModerationError` — постоянная ошибка (объявление удалили, пока задача ждала в очереди; невалидное сообщение). Её не повторяем

**Реализуйте:**

- `backoff_delay(attempt: int) -> float` — exponential backoff с потолком и jitter: `min(base * 2 ** attempt, max_delay) + random.uniform(0, jitter)`
- `handle_with_retry(...)` — до 3 попыток, повторяется только `TemporaryModerationError`, между попытками `await asyncio.sleep(backoff_delay(attempt))`

#### 7.4. DLQ

**Если обработка не удалась (постоянная ошибка или исчерпаны ретраи):**

- Сообщение отправляется в `moderation.requests.dlq` с тем же ключом. Тело: исходное сообщение, тип и текст ошибки, число попыток, время, координаты (`topic`, `partition`, `offset`)
- Задача в `moderation_results` переводится в `failed` с `error_message`
- Offset коммитится, воркер переходит к следующему сообщению

**Запуск:** `python -m jobs.moderation_worker`

### 8. Фоновая задача внутри приложения

После каждого ответа `/predict` и `/simple_predict` записывайте решение модерации в аудит-лог `logs/predictions.jsonl` (одна строка JSON: время, `item_id`, результат, ручка).

- Запись выполняется через FastAPI `BackgroundTasks`, а не внутри обработчика
- Ошибка записи аудит-лога не должна влиять на ответ клиенту

**В README в одном-двух предложениях ответьте: что случится с аудит-записью, если сервис перезапустится сразу после ответа, и почему для задач модерации мы так делать не стали.**

### 9. Задача по расписанию: jobs/moderation_monitor.py

Скрипт, который запускается cron раз в 5 минут и дописывает в `logs/moderation_monitor.log` одну строку JSON с метриками:

- число задач в `pending` и возраст самой старой из них в секундах
- число неотправленных строк в `outbox` и возраст самой старой
- число задач в `failed` за последний час
- флаг `"alert": true`, если самая старая `pending`-задача старше 10 минут

**Требования:**

- если БД недоступна, скрипт не падает с трейсбеком, а пишет строку с `"ok": false` и текстом ошибки
- защита от наложения запусков через `fcntl.flock`: второй экземпляр сразу выходит
- положите в репозиторий `jobs/crontab.example` со строкой для cron (полные пути, вывод в лог)

### 10. Напишите тесты

- `/async_predict`: создаётся задача и событие в outbox; 404 для несуществующего объявления; ошибки валидации 400
- `/moderation_result`: все три статуса и 404
- Транзакционность: если запись в `outbox` упала, задачи в `moderation_results` тоже нет
- Relay: публикует неотправленные строки и помечает их; уже отправленные не трогает (producer можно замокать)
- Воркер:
  - одно и то же событие, обработанное дважды, даёт одно предсказание
  - временная ошибка два раза, потом успех → задача `completed`
  - постоянная ошибка → сразу DLQ, без ретраев, задача `failed`
  - исчерпаны ретраи → DLQ
- `backoff_delay`: значения растут, не превышают потолок, jitter в заданных пределах (используйте параметризацию)
- BackgroundTasks: после `/simple_predict` в аудит-логе появляется запись
- Kafka в тестах не нужна: producer и consumer мокаются, `asyncio.sleep` патчится, чтобы тесты не ждали backoff
- Данные готовятся через фикстуры, повторный запуск тестов не приводит к ошибкам.

### К концу задания ваш сервис:

- принимает задачи на модерацию за миллисекунды и не теряет их, даже если Kafka недоступна;
- выполняет предсказание в отдельном воркере, который переживает дубли, повторяет временные ошибки и откладывает необработанные сообщения в DLQ;
- сам сообщает о застрявших задачах через мониторинг по расписанию.

### Что и как вы отправляете на проверку:

- На проверку нужно отправить ссылку на коммит с изменениями по текущему домашнему заданию.
- В README опишите, как поднять окружение и запустить сервис, relay и воркер (по команде на процесс), и ответ на вопрос из пункта 8.

## Бонусная часть

### Задача 1. Чистка outbox под distributed lock

Реализуйте `jobs/outbox_cleanup.py`: удаляет из `outbox` строки, опубликованные больше суток назад, и записи `processed_events` старше 7 дней. Скрипт берёт `pg_try_advisory_lock`; если замок занят, сразу выходит. Добавьте строку в `crontab.example`.

### Задача 2. Graceful shutdown и масштабирование воркеров

- По `SIGTERM` и `SIGINT` воркер дообрабатывает текущее сообщение, коммитит offset, закрывает consumer и producer и выходит с кодом 0.
- Запустите три воркера в одной группе `moderation-worker` и покажите в README (скриншот Redpanda Console, раздел Consumer Groups), как распределились партиции.
- В README ответьте: сохранится ли порядок обработки задач одного объявления при трёх воркерах и почему.