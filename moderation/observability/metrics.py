from prometheus_client import Counter, Gauge, Histogram

# Бакеты покрывают весь диапазон задержек сервиса:
# 0.002–0.025 с — попадания в кэш Redis и лёгкие чтения из БД;
# 0.05–0.5 с — нормальная работа модели под нагрузкой и запросы с JOIN;
# 1–3 с — граница MODEL_TIMEOUT_S=3;
# 5–10 с — хвосты и полная имитация задержки модели (до 6 с).
HTTP_DURATION_BUCKETS = (
    0.002,
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.0,
    3.0,
    5.0,
    10.0,
)

HTTP_REQUESTS_TOTAL = Counter(
    'http_requests_total',
    'Общее число HTTP-запросов',
    ['method', 'path', 'status'],
)
HTTP_REQUEST_DURATION_SECONDS = Histogram(
    'http_request_duration_seconds',
    'Длительность HTTP-запросов в секундах',
    ['method', 'path'],
    buckets=HTTP_DURATION_BUCKETS,
)
HTTP_IN_FLIGHT_REQUESTS = Gauge(
    'http_in_flight_requests',
    'Число HTTP-запросов в обработке прямо сейчас',
)

MODEL_PREDICTIONS_TOTAL = Counter(
    'model_predictions_total',
    'Результаты вызовов модели модерации',
    ['result'],
)
MODEL_PREDICTION_DURATION_SECONDS = Histogram(
    'model_prediction_duration_seconds',
    'Время работы модели модерации в секундах',
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 6.0, 10.0),
)
MODEL_IN_FLIGHT = Gauge(
    'model_in_flight',
    'Число вызовов модели, выполняющихся прямо сейчас',
)
MODEL_REJECTED_TOTAL = Counter(
    'model_rejected_total',
    'Число вызовов модели, отклонённых bulkhead (load shedding)',
)
CACHE_REQUESTS_TOTAL = Counter(
    'cache_requests_total',
    'Обращения к кэшу Redis',
    ['result'],
)

MODERATION_MESSAGES_TOTAL = Counter(
    'moderation_messages_total',
    'Обработанные воркером сообщения по статусу',
    ['status'],
)
MODERATION_RETRIES_TOTAL = Counter(
    'moderation_retries_total',
    'Число повторных попыток при TemporaryModerationError',
)
MODERATION_DLQ_TOTAL = Counter(
    'moderation_dlq_total',
    'Число сообщений, отправленных в DLQ',
)
MODERATION_TASK_E2E_SECONDS = Histogram(
    'moderation_task_e2e_seconds',
    'Время от created_at задачи до сохранения результата в секундах',
    buckets=(0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0),
)

OUTBOX_UNPUBLISHED = Gauge(
    'outbox_unpublished',
    'Число неотправленных строк в outbox',
)
OUTBOX_OLDEST_UNPUBLISHED_AGE_SECONDS = Gauge(
    'outbox_oldest_unpublished_age_seconds',
    'Возраст самой старой неотправленной строки outbox в секундах',
)
