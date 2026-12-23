import json
import logging
import sys
from contextvars import ContextVar, Token
from datetime import UTC, datetime

import settings

trace_id_var: ContextVar[str | None] = ContextVar('trace_id', default=None)


def get_trace_id() -> str | None:
    return trace_id_var.get()


def set_trace_id(value: str | None) -> Token[str | None]:
    return trace_id_var.set(value)


def reset_trace_id(token: Token[str | None]) -> None:
    trace_id_var.reset(token)


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            'timestamp': datetime.now(tz=UTC).isoformat(),
            'level': record.levelname,
            'logger': record.name,
            'trace_id': get_trace_id(),
            'message': record.getMessage(),
        }
        if record.exc_info:
            payload['exc_info'] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_json_logging(service_name: str, level: int = logging.INFO) -> None:
    formatter = JsonLogFormatter()
    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    root.addHandler(stream_handler)

    settings.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(
        settings.LOGS_DIR / f'{service_name}.jsonl', encoding='utf-8'
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
