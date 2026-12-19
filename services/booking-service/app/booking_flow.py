
"""The booking flow: Booking coordinates Seat, Payment and Notification.

    create : validate -> Seat.hold -> save booking HELD                     (201)
    pay    : idempotency -> BR3 -> claim -> Payment.charge -> Seat.confirm
              -> booking CONFIRMED -> Notification (best effort)          (200)
    cancel : state check -> booking CANCELLED -> Seat.release            (200)
    expire : every HELD booking past its hold -> EXPIRED                 (200)

Business rules live in rules.py, SQL in db.py, HTTP calls in clients.py.
This file only decides the ORDER of the steps and what to undo when one fails.
"""

from opentelemetry import trace as _otel_trace
_business_tracer = _otel_trace.get_tracer(__name__)

import json
import logging
import uuid
from datetime import timedelta

from . import clients, clock, config, db, rules
from .errors import AppError, error_body
from .metrics import BOOKINGS, REFUND_REQUIRED, INR_AT_RISK

log = logging.getLogger("booking-service")


def _view(b: dict) -> dict:
    """The JSON shape of a booking returned by every endpoint."""
    return {
        "bookingId": b["id"],
        "eventId": b["event_id"],
        "seats": b["seats"],
        "customerEmail": b["customer_email"],
        "amount": b["amount"],
        "status": b["status"],
        "holdExpiresAt": clock.iso(b["hold_expires_at"]),
        "paymentId": b.get("payment_id"),
        "createdAt": clock.iso(b["created_at"]),
    }


def _stale_before(now):
    return now - timedelta(seconds=config.PAY_LOCK_TTL_SECONDS)


def _load(booking_id: str) -> dict:
    """Read a booking, lazily expiring it if its hold has elapsed."""
    b = db.get_booking(booking_id)
    if b is None:
        raise AppError(404, "BOOKING_NOT_FOUND",
                       f"Booking {booking_id} does not exist")

    now = clock.now()

    if b["status"] == rules.HELD and rules.is_hold_expired(
        b["hold_expires_at"], now
    ):
        if db.mark_expired(booking_id, now, _stale_before(now)):
            BOOKINGS.labels("booking-service", "EXPIRED").inc()
            log.info(
                "booking expired (found on read)",
                extra={"bookingId": booking_id}
            )
        b = db.get_booking(booking_id)

    return b


# ---------------------------------------------------------------- create
@_business_tracer.start_as_current_span("booking.create", record_exception=False, set_status_on_exception=True)
def create_booking(
    event_id: int,
    seats: list[str],
    customer_email: str
) -> dict:
    seats = rules.check_requested_seats(
        seats, config.MAX_SEATS_PER_BOOKING
    )
    amount = rules.booking_amount(len(seats), config.SEAT_PRICE)
    booking_id = str(uuid.uuid4())

    started = clock.now()
    hold_expires_at = started + timedelta(seconds=config.HOLD_SECONDS)

    try:
        clients.hold_seats(booking_id, event_id, seats)
    except AppError as exc:
        if exc.status_code >= 500:
            clients.release_seats(booking_id, event_id, seats)

        log.info(
            "booking rejected: %s",
            exc.code,
            extra={"eventId": event_id, "seats": seats}
        )
        raise

    try:
        db.insert_booking(
            booking_id,
            event_id,
            customer_email,
            amount,
            seats,
            hold_expires_at,
            started
        )
    except Exception:
        log.exception(
            "could not save booking; releasing seats",
            extra={"bookingId": booking_id}
        )
        clients.release_seats(booking_id, event_id, seats)
        raise

    BOOKINGS.labels("booking-service", "HELD").inc()

    log.info(
        "booking created",
        extra={
            "bookingId": booking_id,
            "seats": seats,
            "status": rules.HELD
        }
    )

    return _view(db.get_booking(booking_id))


def get_booking(booking_id: str) -> dict:
    return _view(_load(booking_id))


# ------------------------------------------------------------------- pay
@_business_tracer.start_as_current_span("booking.idempotency", record_exception=False, set_status_on_exception=True)
def pay_with_idempotency(
    booking_id: str,
    idem_key: str,
    path: str
) -> tuple[int, dict, bool]:
    """BR4 (Booking side). Returns (status_code, body, replayed)."""
    req_hash = rules.request_fingerprint("POST", path, None)

    existing = db.idem_begin(
        idem_key, booking_id, req_hash, clock.now()
    )

    if existing is not None:
        rules.check_idempotent_repeat(
            existing["request_hash"],
            existing["status"],
            req_hash
        )
        log.info(
            "idempotent replay: returning saved response",
            extra={
                "bookingId": booking_id,
                "idempotencyKey": idem_key,
                "savedStatus": existing["response_code"]
            }
        )
        return (
            existing["response_code"],
            json.loads(existing["response_body"]),
            True
        )

    try:
        body = pay(booking_id, idem_key)

    except AppError as exc:
        if rules.is_final_outcome(exc.status_code, exc.code):
            db.idem_finish(
                idem_key,
                exc.status_code,
                json.dumps(error_body(exc.code, exc.message)),
                clock.now()
            )
        else:
            db.idem_drop(idem_key)
        raise

    except Exception:
        db.idem_drop(idem_key)
        raise

    db.idem_finish(
        idem_key, 200, json.dumps(body), clock.now()
    )
    return 200, body, False


@_business_tracer.start_as_current_span("booking.pay", record_exception=False, set_status_on_exception=True)
def pay(booking_id: str, idem_key: str) -> dict:
    b = _load(booking_id)
    now = clock.now()

    # BR3: only a HELD, unexpired booking can be paid.
    rules.check_payable(
        b["status"], b["hold_expires_at"], now
    )

    # Atomic database claim prevents two payments for one booking.
    if not db.claim_for_payment(
        booking_id, idem_key, now, _stale_before(now)
    ):
        b = _load(booking_id)
        rules.check_payable(
            b["status"], b["hold_expires_at"], clock.now()
        )
        raise AppError(
            409,
            "PAYMENT_IN_PROGRESS",
            "Another payment for this booking is in progress"
        )

    # Step 1: charge.
    try:
        payment = clients.charge(
            booking_id, b["amount"], idem_key
        )
    except AppError as exc:
        db.release_pay_lock(
            booking_id, idem_key, clock.now()
        )
        log.warning(
            "payment failed; booking stays HELD: %s",
            exc.code,
            extra={"bookingId": booking_id}
        )
        raise

    payment_id = str(
        payment.get("paymentId") or payment.get("id") or ""
    ) or None

    log.info(
        "payment approved",
        extra={"bookingId": booking_id, "paymentId": payment_id}
    )

    # Step 2: confirm seats.
    try:
        clients.confirm_seats(
            booking_id, b["event_id"], b["seats"]
        )

    except clients.SeatConfirmRejected as rej:
        db.release_pay_lock(
            booking_id, idem_key, clock.now()
        )
        db.mark_expired(
            booking_id, clock.now(), _stale_before(clock.now())
        )

        REFUND_REQUIRED.labels("booking-service").inc()
        INR_AT_RISK.labels("booking-service").inc(
            float(b["amount"])
        )

        log.error(
            "REFUND_REQUIRED: paid but seats could not be confirmed (%s)",
            rej.code,
            extra={
                "bookingId": booking_id,
                "paymentId": payment_id
            }
        )

        raise AppError(
            409,
            "HOLD_EXPIRED",
            f"Seats were released before confirmation; payment {payment_id} "
            "must be refunded"
        )

    except AppError:
        db.release_pay_lock(
            booking_id, idem_key, clock.now()
        )
        log.warning(
            "payment taken but Seat unavailable; retry with the same key",
            extra={"bookingId": booking_id, "paymentId": payment_id}
        )
        raise

    # Step 3: HELD -> CONFIRMED.
    if not db.mark_confirmed(
        booking_id, idem_key, payment_id, clock.now()
    ):
        log.error(
            "could not mark booking CONFIRMED after payment",
            extra={"bookingId": booking_id, "paymentId": payment_id}
        )
        raise AppError(
            409,
            "INVALID_STATE_CHANGE",
            "Booking changed while it was being paid"
        )

    BOOKINGS.labels("booking-service", "CONFIRMED").inc()

    log.info(
        "booking confirmed",
        extra={"bookingId": booking_id, "status": rules.CONFIRMED}
    )

    # Step 4: notification is best effort.
    clients.notify(
        booking_id,
        "BOOKING_CONFIRMED",
        f"Booking {booking_id} confirmed for seats {', '.join(b['seats'])}",
        b["customer_email"]
    )

    return _view(db.get_booking(booking_id))


# ---------------------------------------------------------------- cancel
@_business_tracer.start_as_current_span("booking.cancel", record_exception=False, set_status_on_exception=True)
def cancel(booking_id: str) -> dict:
    b = _load(booking_id)
    rules.ensure_transition(b["status"], rules.CANCELLED)

    now = clock.now()

    if not db.mark_cancelled(
        booking_id, now, _stale_before(now)
    ):
        b = _load(booking_id)
        rules.ensure_transition(
            b["status"], rules.CANCELLED
        )
        raise AppError(
            409,
            "PAYMENT_IN_PROGRESS",
            "Booking is being paid right now and cannot be cancelled"
        )

    BOOKINGS.labels("booking-service", "CANCELLED").inc()

    log.info(
        "booking cancelled",
        extra={"bookingId": booking_id, "status": rules.CANCELLED}
    )

    clients.release_seats(
        booking_id, b["event_id"], b["seats"]
    )
    clients.notify(
        booking_id,
        "BOOKING_CANCELLED",
        f"Booking {booking_id} cancelled",
        b["customer_email"]
    )

    return _view(db.get_booking(booking_id))


# ---------------------------------------------------------------- expire
@_business_tracer.start_as_current_span("booking.expire_due", record_exception=False, set_status_on_exception=True)
def expire_due() -> dict:
    """Mark every eligible HELD booking as EXPIRED. Safe to run twice."""
    now = clock.now()

    count = db.expire_due_bookings(
        now, _stale_before(now)
    )

    if count > 0:
        BOOKINGS.labels("booking-service", "EXPIRED").inc(count)

    log.info(
        "expiry run",
        extra={"expiredCount": count}
    )

    return {"expiredCount": count}
