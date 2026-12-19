
"""Payment API routes."""

from opentelemetry import trace as _otel_trace
_business_tracer = _otel_trace.get_tracer(__name__)

from decimal import Decimal

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from ..rules import process_payment

router = APIRouter(prefix="/api/v1/payments", tags=["payments"])


class PaymentRequest(BaseModel):
    bookingId: str = Field(min_length=1, max_length=100)
    amount: Decimal = Field(gt=0, max_digits=10, decimal_places=2)


@router.post("", status_code=201)
@_business_tracer.start_as_current_span("payment.create", record_exception=False, set_status_on_exception=True)
def create_payment(
    body: PaymentRequest,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=1),
):
    return process_payment(
        booking_id=body.bookingId,
        amount=body.amount,
        idempotency_key=idempotency_key,
    )
