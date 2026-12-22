import os
from pathlib import Path

KAFKA_BOOTSTRAP = os.getenv('KAFKA_BOOTSTRAP', 'localhost:9092')
MODERATION_TOPIC = os.getenv('MODERATION_TOPIC', 'moderation.requests')
MODERATION_DLQ_TOPIC = os.getenv('MODERATION_DLQ_TOPIC', 'moderation.requests.dlq')
CONSUMER_GROUP = os.getenv('CONSUMER_GROUP', 'moderation-worker')

LOGS_DIR = Path(__file__).with_name('logs')
