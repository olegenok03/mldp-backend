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

LOGS_DIR = Path(__file__).with_name('logs')
