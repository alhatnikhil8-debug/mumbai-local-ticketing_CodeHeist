import json
import ast
import math
import subprocess
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
DASH = ROOT / "dashboards"
ALERTS = ROOT / "provisioning/alerting/alerts.json"
DS = {"type": "prometheus", "uid": "prometheus"}

REQ = "ticketing_http_requests_total"
HIST = "ticketing_http_request_duration_seconds"
GATEWAY = 'service="mock-gateway",method="POST"'

def save(path, obj):
    path.write_text(json.dumps(obj, indent=2) + "\n")
    print("Updated:", path.name)

def load(uid):
    return json.loads((DASH / f"{uid}.json").read_text())

def panel(pid, title, query, unit="short"):
    return {
        "id": pid,
        "title": title,
        "type": "timeseries",
        "datasource": DS,
        "gridPos": {
            "x": ((pid-1)%2)*12,
            "y": ((pid-1)//2)*8,
            "w": 12, "h": 8
        },
        "targets": [{"refId": "A", "expr": query}],
        "fieldConfig": {
            "defaults": {"unit": unit},
            "overrides": []
        },
        "options": {}
    }

def update(data, pid, title, query):
    for p in data["panels"]:
        if p["id"] == pid:
            p["title"] = title
            p["datasource"] = DS
            p["targets"][0]["expr"] = query

def discover(var):
    for ref in ["origin/integration/final",
                "origin/feature/prometheus-metrics"]:
        try:
            source = subprocess.check_output(
                ["git", "show",
                 ref + ":services/booking-service/app/metrics.py"],
                text=True, stderr=subprocess.DEVNULL
            )
            for n in ast.walk(ast.parse(source)):
                if isinstance(n, ast.Assign):
                    if not any(isinstance(t, ast.Name) and
                               t.id == var for t in n.targets):
                        continue
                    c = n.value
                    if isinstance(c, ast.Call) and c.args:
                        kind = getattr(c.func, "id", "")
                        name = ast.literal_eval(c.args[0])
                        labels = ast.literal_eval(c.args[2]) if len(c.args)>2 else []
                        if kind == "Counter" and not name.endswith("_total"):
                            name += "_total"
                        return name, kind, labels
        except Exception:
            continue
    return None

def count_metric(m, window="30m"):
    if m[1] == "Counter":
        return f"sum(increase({m[0]}[{window}]))"
    return f"sum({m[0]})"

def gateway_count(w):
    return f'sum(increase({REQ}{{{GATEWAY}}}[{w}]))'

def availability_burn(w):
    total = gateway_count(w)
    bad = f'sum(increase({REQ}{{{GATEWAY},status=~"5.."}}[{w}]))'
    return f'(({bad} or (0 * {total})) / clamp_min({total},1)) / 0.01'

def latency_burn(w):
    total = f'sum(increase({HIST}_count{{{GATEWAY}}}[{w}]))'
    good = f'sum(increase({HIST}_bucket{{{GATEWAY},le="2.5"}}[{w}]))'
    return f'(1 - ({good} / clamp_min({total},1))) / 0.05'

def guarded_burn(fn):
    return (
        f'(({fn("5m")}) > bool 5) * '
        f'(({fn("30m")}) > bool 5) * '
        f'({gateway_count("5m")} >= bool 20)'
    )

def explore(uid, query):
    panes = {"main": {
        "datasource": uid,
        "queries": [query],
        "range": {"from": "now-30m", "to": "now"}
    }}
    return "/explore?" + urlencode({
        "schemaVersion": 1, "orgId": 1,
        "panes": json.dumps(panes)
    })

links = [
    {
        "title": "Investigate Booking Traces",
        "type": "link",
        "url": explore("tempo", {
            "refId": "A",
            "datasource": {"type": "tempo", "uid": "tempo"},
            "queryType": "traceql",
            "query": '{ resource.service.name = "booking-service" }'
        }),
        "targetBlank": True
    },
    {
        "title": "Explore Application Logs",
        "type": "link",
        "url": explore("loki", {
            "refId": "A",
            "datasource": {"type": "loki", "uid": "loki"},
            "expr": ""
        }),
        "targetBlank": True
    }
]

def live_query(query):
    try:
        url = "http://localhost:9090/api/v1/query?" + urlencode({"query": query})
        with urlopen(url, timeout=3) as response:
            result = json.load(response)
        values = result["data"]["result"]
        return bool(values) and all(
            math.isfinite(float(v["value"][1])) for v in values
        )
    except Exception:
        return False

def run(verify=False):
    booking = load("booking-payment")
    corridor = load("corridor-monitoring")
    gateway = load("gateway-monitoring")
    financial = load("financial-impact")

    bookings = discover("BOOKINGS")
    refunds = discover("REFUND_REQUIRED")
    money = discover("INR_AT_RISK")

    if bookings and "status" in bookings[2]:
        name = bookings[0]
        update(booking, 1, "Booking Holds per Second",
               f'sum(rate({name}{{status="HELD"}}[5m]))')
        update(booking, 2, "Booking Status Transitions",
               f'sum by(status)(increase({name}[30m]))')
        update(booking, 5, "Terminal Booking Confirmation %",
               f'100 * sum(increase({name}{{status="CONFIRMED"}}[30m])) / '
               f'(sum(increase({name}{{status=~"CONFIRMED|EXPIRED|CANCELLED"}}[30m])) > 0)')
        if "route_corridor" in bookings[2]:
            update(corridor, 1, "Bookings by Corridor",
                   f'sum by(route_corridor)(rate({name}{{status="HELD"}}[5m]))')
            update(corridor, 2, "Confirmed by Corridor",
                   f'sum by(route_corridor)(rate({name}{{status="CONFIRMED"}}[5m]))')
            update(corridor, 3, "Expired by Corridor",
                   f'sum by(route_corridor)(rate({name}{{status="EXPIRED"}}[5m]))')

    update(booking, 3, "Payment HTTP Request Rate",
           f'sum(rate({REQ}{{service="payment-service",method="POST"}}[5m]))')
    update(booking, 4, "Payment HTTP 2xx % (Proxy)",
           f'100 * sum(rate({REQ}{{service="payment-service",method="POST",status=~"2.."}}[5m])) / '
           f'(sum(rate({REQ}{{service="payment-service",method="POST"}}[5m])) > 0)')
    update(booking, 6, "Seat Reservation Conflicts",
           'sum(rate(ticketing_seat_conflicts_total{service="seat-service"}[5m]))')

    update(gateway, 1, "Gateway P95 Latency",
           f'histogram_quantile(0.95,sum by(le)(rate({HIST}_bucket{{{GATEWAY}}}[5m])))')
    update(gateway, 2, "Gateway P99 Latency",
           f'histogram_quantile(0.99,sum by(le)(rate({HIST}_bucket{{{GATEWAY}}}[5m])))')
    update(gateway, 3, "Gateway HTTP 5xx Rate",
           f'sum(rate({REQ}{{{GATEWAY},status=~"5.."}}[5m]))')
    update(gateway, 4, "Gateway HTTP 5xx %",
           f'100 * (sum(rate({REQ}{{{GATEWAY},status=~"5.."}}[5m])) or '
           f'(0 * sum(rate({REQ}{{{GATEWAY}}}[5m])))) / '
           f'(sum(rate({REQ}{{{GATEWAY}}}[5m])) > 0)')

    gateway["panels"] = [
        p for p in gateway["panels"] if p["id"] not in (5, 6)
    ] + [
        panel(5, "Availability SLO Burn Rate",
              availability_burn("5m")),
        panel(6, "Latency SLO Burn Rate",
              latency_burn("5m"))
    ]

    update(financial, 4, "Expired Seat Holds per Second",
           'sum(rate(ticketing_expired_holds_total{service="seat-service"}[5m]))')

    if refunds:
        update(financial, 2, "REFUND_REQUIRED Incidents",
               count_metric(refunds))
        update(financial, 3, "Paid Without Ticket Incidents",
               count_metric(refunds))
    if money:
        title = "INR Newly at Risk (30m)" if money[1] == "Counter" else "Outstanding INR at Risk"
        update(financial, 1, title, count_metric(money))

    overview = {
        "uid": "operational-overview",
        "title": "00 - Mumbai Local SRE Overview",
        "tags": ["CODEHEIST", "Mumbai Local", "SRE"],
        "schemaVersion": 39,
        "version": 1,
        "editable": True,
        "refresh": "10s",
        "time": {"from": "now-30m", "to": "now"},
        "panels": [
            panel(1, "Service Scrape Health",
                  'up{job=~"booking-service|seat-service|payment-service|notification-service|mock-gateway"}'),
            panel(2, "Requests per Second",
                  f'sum by(service)(rate({REQ}{{route!~"/health|/metrics"}}[5m]))'),
            panel(3, "HTTP Errors per Second",
                  'sum by(service,status)(rate(ticketing_http_errors_total[5m]))'),
            panel(4, "HTTP 5xx per Second",
                  f'sum by(service)(rate({REQ}{{status=~"5.."}}[5m]))'),
            panel(5, "P95 Service Latency",
                  f'histogram_quantile(0.95,sum by(service,le)(rate({HIST}_bucket[5m])))', "s"),
            panel(6, "P99 Service Latency",
                  f'histogram_quantile(0.99,sum by(service,le)(rate({HIST}_bucket[5m])))', "s")
        ]
    }

    for d in [booking, corridor, gateway, financial, overview]:
        d["links"] = links
        save(DASH / (d["uid"] + ".json"), d)

    rules = json.loads(ALERTS.read_text())
    for group in rules["groups"]:
        for r in group["rules"]:
            uid = r["uid"]
            ann = r.setdefault("annotations", {})
            query = None

            if uid == "gateway-failure":
                query = guarded_burn(availability_burn)
                ann["__panelId__"] = "5"
                ann["description"] = "99% availability SLO; burn above 5x over 5m and 30m; minimum 20 requests."
            elif uid == "gateway-latency":
                query = guarded_burn(latency_burn)
                ann["__panelId__"] = "6"
                ann["description"] = "95% within 2.5s SLO; burn above 5x over 5m and 30m; minimum 20 requests."
            elif uid == "hold-expiry":
                query = 'sum(increase(ticketing_expired_holds_total{service="seat-service"}[5m])) > bool 10'
                ann["__panelId__"] = "4"
            elif uid == "paid-without-ticket":
                ann["__panelId__"] = "3"
                if refunds:
                    query = count_metric(refunds, "5m")
            elif uid == "refund-required":
                ann["__panelId__"] = "2"
                if refunds:
                    query = count_metric(refunds, "5m")

            if query:
                r["data"][0]["model"]["expr"] = query
                if verify:
                    r["isPaused"] = not live_query(query)
            else:
                r["isPaused"] = True

            # Avoid duplicate incident notifications for the same refund event.
            if uid == "refund-required" and refunds:
                r["isPaused"] = True

            print("Alert:", uid, "Paused:", r.get("isPaused"))

    save(ALERTS, rules)

    for path in DASH.glob("*.json"):
        json.loads(path.read_text())
    json.loads(ALERTS.read_text())

    print("JSON validation passed.")
    print("Booking metric:", bookings)
    print("Refund metric:", refunds)
    print("INR metric:", money)

if __name__ == "__main__":
    run(verify=True)
