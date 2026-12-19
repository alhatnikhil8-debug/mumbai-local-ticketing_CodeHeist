
"""Fake payment gateway for the Mumbai Local Observability Hackathon."""

from opentelemetry import trace as _otel_trace
_business_tracer = _otel_trace.get_tracer(__name__)


import asyncio
import os
import random

import uuid
from fastapi import FastAPI, Request
from .logging_setup import correlation_id_var, setup_logging
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .metrics import install_metrics

SERVICE_NAME = "mock-gateway"
log = setup_logging(SERVICE_NAME)
app = FastAPI(title="Mock Payment Gateway", version="1.1.0")
install_metrics(app, "mock-gateway")

@app.middleware("http")
async def correlation_middleware(request: Request, call_next):
    cid = request.headers.get("X-Correlation-Id") or str(uuid.uuid4())
    token = correlation_id_var.set(cid)
    try:
        log.info("request %s %s", request.method, request.url.path)
        response = await call_next(request)
        response.headers["X-Correlation-Id"] = cid
        log.info("response %s", response.status_code)
        return response
    finally:
        correlation_id_var.reset(token)

state = {"mode": "ok"}

# Configurable fault-injection settings
FLAKY_FAILURE_RATE = float(os.getenv("FLAKY_FAILURE_RATE", "0.27"))
FLAKY_SPIKE_MIN = float(os.getenv("FLAKY_SPIKE_MIN", "2"))
FLAKY_SPIKE_MAX = float(os.getenv("FLAKY_SPIKE_MAX", "6"))

LIMBO_DELAY_SECONDS = float(os.getenv("LIMBO_DELAY_SECONDS", "3.5"))

MYSTERY_FAILURE_RATE = float(os.getenv("MYSTERY_FAILURE_RATE", "0.15"))
MYSTERY_DELAY_MIN = float(os.getenv("MYSTERY_DELAY_MIN", "1.5"))
MYSTERY_DELAY_MAX = float(os.getenv("MYSTERY_DELAY_MAX", "4.5"))


class Charge(BaseModel):
    bookingId: str
    amount: float


class Mode(BaseModel):
    mode: str


def gateway_error(code: str, message: str):
    return JSONResponse(
        status_code=503,
        content={
            "code": code,
            "message": message,
            "correlationId": "-"
        }
    )


@app.get("/health")
def health():
    return {
        "status": "UP",
        "service": "mock-gateway",
        "mode": state["mode"]
    }


@app.post("/charge")
@_business_tracer.start_as_current_span("gateway.charge", record_exception=False, set_status_on_exception=True)
async def charge(body: Charge):
    mode = state["mode"]

    # Existing failure modes
    if mode == "down":
        return gateway_error("GATEWAY_DOWN", "Gateway is down")

    if mode == "slow":
        await asyncio.sleep(10)

    # Intermittent failures and random tail latency
    elif mode == "flaky":
        if random.random() < FLAKY_FAILURE_RATE:
            return gateway_error(
                "GATEWAY_INTERMITTENT_FAILURE",
                "Temporary gateway failure"
            )

        if random.random() < 0.30:
            await asyncio.sleep(
                random.uniform(FLAKY_SPIKE_MIN, FLAKY_SPIKE_MAX)
            )

    # Gateway approves only after the booking hold may have expired.
    # This intentionally creates a delayed-approval scenario.
    elif mode == "limbo":
        await asyncio.sleep(LIMBO_DELAY_SECONDS)

    # Combined hidden fault: intermittent 503 + random latency.
    elif mode == "mystery":
        await asyncio.sleep(
            random.uniform(MYSTERY_DELAY_MIN, MYSTERY_DELAY_MAX)
        )

        if random.random() < MYSTERY_FAILURE_RATE:
            return gateway_error(
                "MYSTERY_GATEWAY_FAILURE",
                "Unexpected payment gateway response"
            )

    return {
        "status": "APPROVED",
        "bookingId": body.bookingId,
        "amount": body.amount
    }


@app.post("/admin/mode")
def set_mode(body: Mode):
    allowed_modes = (
        "ok",
        "down",
        "slow",
        "flaky",
        "limbo",
        "mystery"
    )

    if body.mode not in allowed_modes:
        return JSONResponse(
            status_code=400,
            content={
                "code": "VALIDATION_ERROR",
                "message": f"mode must be one of: {', '.join(allowed_modes)}",
                "correlationId": "-"
            }
        )

    state["mode"] = body.mode
    return {"mode": state["mode"]}

# OpenTelemetry distributed tracing
from .tracing import setup_tracing
setup_tracing(app, "mock-gateway")
