import json
from pathlib import Path

output = Path(__file__).parent / "dashboards"
output.mkdir(parents=True, exist_ok=True)

def panel(title, query, pid, unit="short", kind="timeseries"):
    return {
        "id": pid,
        "title": title,
        "type": kind,
        "datasource": {"type": "prometheus", "uid": "${DS_PROMETHEUS}"},
        "gridPos": {
            "x": ((pid-1) % 2)*12,
            "y": ((pid-1)//2)*8,
            "w": 12,
            "h": 8
        },
        "targets": [
            {"expr": query, "refId": "A"}
        ],
        "fieldConfig": {
            "defaults": {"unit": unit},
            "overrides": []
        },
        "options": {}
    }

def dashboard(uid, title, panels):
    data = {
        "uid": uid,
        "title": title,
        "tags": ["CODEHEIST", "Mumbai Local", "Draft"],
        "schemaVersion": 39,
        "version": 1,
        "editable": True,
        "refresh": "10s",
        "description": "Draft: business metric names require verification.",
        "time": {"from": "now-30m", "to": "now"},
        "templating": {
            "list": [{
                "name": "DS_PROMETHEUS",
                "type": "datasource",
                "query": "prometheus",
                "label": "Prometheus"
            }]
        },
        "panels": panels
    }
    (output / f"{uid}.json").write_text(
        json.dumps(data, indent=2)
    )
    print(f"Created: {uid}.json")

dashboard("booking-payment", "01 - Booking and Payment", [
    panel("Booking Rate", "sum(rate(booking_total[5m]))", 1),
    panel("Booking Status", "sum by (status) (increase(booking_total[30m]))", 2),
    panel("Payment Rate", "sum(rate(payment_total[5m]))", 3),
    panel("Payment Success Rate",
          '100 * sum(rate(payment_total{status="SUCCESS"}[5m])) / (sum(rate(payment_total[5m])) > 0)',
          4, "percent"),
    panel("Booking Completion Rate",
          '100 * sum(rate(booking_total{status="CONFIRMED"}[5m])) / (sum(rate(booking_total{status="HELD"}[5m])) > 0)',
          5, "percent"),
    panel("Duplicate Conflicts", "sum(rate(booking_conflicts_total[5m]))", 6)
])

dashboard("corridor-monitoring", "02 - Corridor Monitoring", [
    panel("Bookings by Corridor",
          "sum by (route_corridor) (rate(booking_total[5m]))", 1),
    panel("Confirmed Bookings",
          'sum by (route_corridor) (rate(booking_total{status="CONFIRMED"}[5m]))', 2),
    panel("Expired Bookings",
          'sum by (route_corridor) (rate(booking_total{status="EXPIRED"}[5m]))', 3),
    panel("Corridor P95 Latency",
          "histogram_quantile(0.95, sum by (le,route_corridor) (rate(booking_duration_seconds_bucket[5m])))",
          4, "s")
])

dashboard("gateway-monitoring", "03 - Gateway Monitoring", [
    panel("Gateway P95 Latency",
          "histogram_quantile(0.95, sum by (le) (rate(gateway_duration_seconds_bucket[5m])))",
          1, "s"),
    panel("Gateway P99 Latency",
          "histogram_quantile(0.99, sum by (le) (rate(gateway_duration_seconds_bucket[5m])))",
          2, "s"),
    panel("Gateway Failures",
          "sum(rate(gateway_failures_total[5m]))", 3),
    panel("Gateway Failure Percentage",
          "100 * sum(rate(gateway_failures_total[5m])) / (sum(rate(gateway_requests_total[5m])) > 0)",
          4, "percent")
])

dashboard("financial-impact", "04 - Financial Impact", [
    panel("Rupees at Risk", "sum(rupees_at_risk)", 1, "currencyINR", "stat"),
    panel("REFUND_REQUIRED Transactions",
          "sum(refund_required_pending)", 2, "short", "stat"),
    panel("Paid Without Ticket",
          "sum(paid_without_ticket)", 3, "short", "stat"),
    panel("Hold Expiry Rate",
          "sum(rate(hold_expired_total[5m]))", 4)
])

print("All four dashboard drafts generated successfully.")

from finalize_grafana import run as finalize
finalize()
