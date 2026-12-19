import time

from fastapi import Request
from fastapi.responses import Response
from prometheus_client import (
    Counter,
    Histogram,
    generate_latest,
    CONTENT_TYPE_LATEST,
)

# HTTP metrics
REQUESTS = Counter(
    "ticketing_http_requests",
    "Total HTTP requests",
    ["service", "method", "route", "status"],
)

ERRORS = Counter(
    "ticketing_http_errors",
    "Total HTTP error responses",
    ["service", "route", "status"],
)

LATENCY = Histogram(
    "ticketing_http_request_duration_seconds",
    "HTTP request latency",
    ["service", "method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

# Seat business metrics
SEAT_CONFLICTS = Counter(
    "ticketing_seat_conflicts",
    "Seat reservation conflicts",
    ["service", "reason"],
)

EXPIRED_HOLDS = Counter(
    "ticketing_expired_holds",
    "Number of expired seat holds",
    ["service"],
)


def install_metrics(app, service_name):
    @app.middleware("http")
    async def collect_http_metrics(request: Request, call_next):
        if request.url.path == "/metrics":
            return await call_next(request)

        start = time.perf_counter()
        status = "500"

        try:
            response = await call_next(request)
            status = str(response.status_code)
            return response
        finally:
            elapsed = time.perf_counter() - start
            route_obj = request.scope.get("route")
            route = getattr(route_obj, "path", "unmatched")

            REQUESTS.labels(
                service_name, request.method, route, status
            ).inc()

            LATENCY.labels(
                service_name, request.method, route
            ).observe(elapsed)

            if int(status) >= 400:
                ERRORS.labels(service_name, route, status).inc()

    async def metrics_endpoint(request: Request):
        return Response(
            content=generate_latest(),
            media_type=CONTENT_TYPE_LATEST,
        )

    app.add_route("/metrics", metrics_endpoint, methods=["GET"])


BOOKINGS = Counter(
    "ticketing_bookings",
    "Booking status transitions",
    ["service", "status"],
)

REFUND_REQUIRED = Counter(
    "ticketing_refund_required",
    "Refund required incidents",
    ["service"],
)

INR_AT_RISK = Counter(
    "ticketing_inr_at_risk",
    "Cumulative INR entering refund-required state",
    ["service"],
)
