from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
from starlette.responses import Response
from starlette.middleware.base import BaseHTTPMiddleware
import time

HTTP_REQUESTS = Counter(
    "ticketing_http_requests_total",
    "Total HTTP requests",
    ["service", "method", "route", "status"],
)

HTTP_ERRORS = Counter(
    "ticketing_http_errors_total",
    "Total HTTP error responses",
    ["service", "route", "status"],
)

HTTP_DURATION = Histogram(
    "ticketing_http_request_duration_seconds",
    "HTTP request latency",
    ["service", "method", "route"],
)

SEAT_CONFLICTS = Counter(
    "ticketing_seat_conflicts",
    "Seat reservation conflicts",
    ["service", "reason"],
)

EXPIRED_HOLDS = Counter(
    "ticketing_expired_holds",
    "Expired seat holds",
    ["service"],
)


class MetricsMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, service_name):
        super().__init__(app)
        self.service_name = service_name

    async def dispatch(self, request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        duration = time.perf_counter() - start

        route = request.url.path
        if request.scope.get("route"):
            route = request.scope["route"].path

        status = str(response.status_code)

        HTTP_REQUESTS.labels(
            self.service_name, request.method, route, status
        ).inc()

        if response.status_code >= 400:
            HTTP_ERRORS.labels(self.service_name, route, status).inc()

        HTTP_DURATION.labels(
            self.service_name, request.method, route
        ).observe(duration)

        return response


def install_metrics(app, service_name):
    app.add_middleware(MetricsMiddleware, service_name=service_name)

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        return Response(
            generate_latest(),
            media_type=CONTENT_TYPE_LATEST,
        )
