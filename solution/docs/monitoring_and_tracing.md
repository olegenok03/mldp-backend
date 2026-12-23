# Мониторинг, алертинг и сквозной `trace_id`

## 1. Проверка работы мониторинга

1. **Эндпоинты метрик и health checks:**
   - `GET http://localhost:8000/metrics` — RED-метрики, `model_*`, `cache_requests_total`;
   - `GET http://localhost:8001/metrics` — метрики воркера (`moderation_messages_total`, `moderation_retries_total`, `moderation_dlq_total`, `moderation_task_e2e_seconds`);
   - `GET http://localhost:8002/metrics` — метрики relay (`outbox_unpublished`, `outbox_oldest_unpublished_age_seconds`);
   - `GET http://localhost:8000/health/live` — всегда `200`;
   - `GET http://localhost:8000/health/ready` — `200` (`ok`), `200` (`degraded`) при недоступном Redis, `503` (`unready`) при недоступном PostgreSQL.
2. **Prometheus (`http://localhost:9090`):**
   - `/targets` — все 3 job (`api`, `worker`, `relay`) в состоянии `UP` (интервал сбора 5s);
   - `/alerts` — правило `SimplePredictErrorBudgetBurn` (`observability/prometheus/alerts.yml`).
3. **Grafana (`http://localhost:3000`):**
   - Дашборд подключается автоматически через provisioning (`observability/grafana/provisioning/dashboards/json/moderation.json`).

## 2. Проверка алерта `SimplePredictErrorBudgetBurn`

При запуске API с `MODEL_FAILURE_RATE=0.2` и нагрузкой `k6` (`RATE=20`, `DURATION=2m`) доля `5xx` превышает порог `14.4 × 0.005 = 7.2%` одновременно на окнах `1h` и `5m`, и алерт переходит в `FIRING`:

![Алерт SimplePredictErrorBudgetBurn в состоянии firing](alert.png)

## 3. Сквозной `trace_id`

`TraceIdMiddleware` берёт `trace_id` из заголовка `X-Request-ID` (или генерирует UUID), кладёт его в `contextvars` и возвращает в заголовке ответа. Далее `trace_id` сохраняется в колонке `outbox.trace_id` (миграция `V004__outbox_trace_id.sql`), передаётся в Kafka-заголовке `trace_id` и подхватывается воркером.

Все три процесса пишут структурированные JSON-логи в stdout и в `moderation/logs/{api,relay,worker}.jsonl`. В метрики Prometheus `trace_id` не попадает.

Пример вызова `POST /async_predict` с `X-Request-ID: demo-trace-hw6-001` (ответ `200`, `X-Request-ID: demo-trace-hw6-001`, `{"task_id":155,"status":"pending"}`):

```json
// logs/api.jsonl
{"timestamp": "2026-12-23T05:49:47.582876+00:00", "level": "INFO", "logger": "routers.moderation", "trace_id": "demo-trace-hw6-001", "message": "Создана задача модерации task_id=155 для item_id=207"}

// logs/relay.jsonl
{"timestamp": "2026-12-23T05:49:48.320509+00:00", "level": "INFO", "logger": "outbox_relay", "trace_id": "demo-trace-hw6-001", "message": "Опубликовано событие event_id=f2ec18b0-846f-4bcd-b26d-d02302c1cb26 в topic=moderation.requests key=207"}

// logs/worker.jsonl
{"timestamp": "2026-12-23T05:49:48.316415+00:00", "level": "INFO", "logger": "moderation_worker", "trace_id": "demo-trace-hw6-001", "message": "Получено сообщение: partition=0 offset=0 key=207"}
{"timestamp": "2026-12-23T05:49:48.436935+00:00", "level": "INFO", "logger": "moderation_worker", "trace_id": "demo-trace-hw6-001", "message": "Обработано: f2ec18b0-846f-4bcd-b26d-d02302c1cb26 (новое=True)"}
```
