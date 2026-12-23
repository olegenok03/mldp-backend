import time
from collections.abc import Awaitable, Callable
from uuid import uuid4

from observability.logging import reset_trace_id, set_trace_id
from observability.metrics import (
    HTTP_IN_FLIGHT_REQUESTS,
    HTTP_REQUEST_DURATION_SECONDS,
    HTTP_REQUESTS_TOTAL,
)
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

_EXCLUDED_PATHS = frozenset({'/metrics', '/health/live', '/health/ready'})
TRACE_ID_HEADER = 'X-Request-ID'


class TraceIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        trace_id = request.headers.get(TRACE_ID_HEADER) or str(uuid4())
        token = set_trace_id(trace_id)
        try:
            response = await call_next(request)
            response.headers[TRACE_ID_HEADER] = trace_id
            return response
        finally:
            reset_trace_id(token)


def _resolve_route_path(request: Request) -> str:
    route = request.scope.get('route')
    if route is not None and hasattr(route, 'path'):
        return str(route.path)
    return 'unmatched'


class PrometheusMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.url.path in _EXCLUDED_PATHS:
            return await call_next(request)

        method = request.method
        status_code = '500'
        HTTP_IN_FLIGHT_REQUESTS.inc()
        start = time.perf_counter()
        try:
            response = await call_next(request)
            status_code = str(response.status_code)
            return response
        finally:
            duration = time.perf_counter() - start
            path = _resolve_route_path(request)
            HTTP_REQUEST_DURATION_SECONDS.labels(method=method, path=path).observe(
                duration
            )
            HTTP_REQUESTS_TOTAL.labels(
                method=method, path=path, status=status_code
            ).inc()
            HTTP_IN_FLIGHT_REQUESTS.dec()
