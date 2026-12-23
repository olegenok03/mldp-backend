import os
from pathlib import Path

KAFKA_BOOTSTRAP = os.getenv('KAFKA_BOOTSTRAP', 'localhost:9092')
MODERATION_TOPIC = os.getenv('MODERATION_TOPIC', 'moderation.requests')
MODERATION_DLQ_TOPIC = os.getenv('MODERATION_DLQ_TOPIC', 'moderation.requests.dlq')
CONSUMER_GROUP = os.getenv('CONSUMER_GROUP', 'moderation-worker')

REDIS_HOST = os.getenv('REDIS_HOST', 'localhost')
REDIS_PORT = int(os.getenv('REDIS_PORT', '6379'))

MODEL_DELAY_MIN_S = float(os.getenv('MODEL_DELAY_MIN_S', '0.1'))
MODEL_DELAY_MAX_S = float(os.getenv('MODEL_DELAY_MAX_S', '6.0'))
MODEL_FAILURE_RATE = float(os.getenv('MODEL_FAILURE_RATE', '0'))
MODEL_TIMEOUT_S = float(os.getenv('MODEL_TIMEOUT_S', '3'))
MODEL_MAX_CONCURRENCY = int(os.getenv('MODEL_MAX_CONCURRENCY', '0'))
MODEL_QUEUE_TIMEOUT_S = float(os.getenv('MODEL_QUEUE_TIMEOUT_S', '0.1'))

POSTGRES_USER = os.getenv('POSTGRES_USER', 'postgres')
POSTGRES_PASSWORD = os.getenv('POSTGRES_PASSWORD', 'postgres')
POSTGRES_DATABASE = os.getenv('POSTGRES_DATABASE', 'hw')
POSTGRES_HOST = os.getenv('POSTGRES_HOST', 'localhost')
POSTGRES_PORT = int(os.getenv('POSTGRES_PORT', '5435'))
PG_POOL_MAX = int(os.getenv('PG_POOL_MAX', '5'))
PG_POOL_ACQUIRE_TIMEOUT_S = float(os.getenv('PG_POOL_ACQUIRE_TIMEOUT_S', '2.0'))

LOGS_DIR = Path(__file__).with_name('logs')
