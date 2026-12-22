import json
import logging
from datetime import UTC, datetime

import settings

logger = logging.getLogger('audit')
AUDIT_LOG_FILE = settings.LOGS_DIR / 'predictions.jsonl'


def log_prediction(item_id: int, result: bool, endpoint: str) -> None:
    record = {
        'timestamp': datetime.now(UTC).isoformat(),
        'item_id': item_id,
        'result': result,
        'endpoint': endpoint,
    }
    try:
        settings.LOGS_DIR.mkdir(exist_ok=True)
        with AUDIT_LOG_FILE.open('a', encoding='utf-8') as file:
            file.write(json.dumps(record, ensure_ascii=False) + '\n')
    except Exception:
        logger.exception('Не удалось записать аудит-лог для item_id=%s', item_id)
