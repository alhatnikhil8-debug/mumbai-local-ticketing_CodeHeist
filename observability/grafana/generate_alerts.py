import json
from pathlib import Path
from urllib.request import urlopen

sources = json.load(
    urlopen("http://localhost:3000/api/datasources")
)

uid = next(
    d["uid"] for d in sources
    if d["type"] == "prometheus"
)

rules = []

def alert(name, rule_uid, query, severity,
          duration, dashboard, description):

    rules.append({
        "uid": rule_uid,
        "title": name,
        "condition": "B",
        "data": [
            {
                "refId": "A",
                "relativeTimeRange": {
                    "from": 300,
                    "to": 0
                },
                "datasourceUid": uid,
                "model": {
                    "expr": query,
                    "instant": True,
                    "range": False,
                    "refId": "A"
                }
            },
            {
                "refId": "B",
                "relativeTimeRange": {
                    "from": 0,
                    "to": 0
                },
                "datasourceUid": "__expr__",
                "model": {
                    "type": "math",
                    "expression": "$A > 0",
                    "refId": "B",
                    "datasource": {
                        "type": "__expr__",
                        "uid": "__expr__"
                    }
                }
            }
        ],
        "noDataState": "NoData",
        "execErrState": "Error",
        "for": duration,
        "annotations": {
            "summary": name,
            "description": description,
            "__dashboardUid__": dashboard,
            "__panelId__": "1"
        },
        "labels": {
            "severity": severity,
            "team": "CODEHEIST"
        },
        "isPaused": True
    })

alert(
    "Paid Without Ticket",
    "paid-without-ticket",
    "sum(paid_without_ticket)",
    "critical", "1m", "financial-impact",
    "Investigate paid transactions without issued tickets."
)

alert(
    "REFUND_REQUIRED Transactions",
    "refund-required",
    "sum(refund_required_pending)",
    "critical", "1m", "financial-impact",
    "Investigate pending refunds and INR at risk."
)

alert(
    "High Gateway Failure Rate",
    "gateway-failure",
    """(
      100 * sum(rate(gateway_failures_total[5m]))
      / sum(rate(gateway_requests_total[5m]))
      > bool 5
    ) and (
      sum(increase(gateway_requests_total[5m])) >= 20
    )""",
    "critical", "2m", "gateway-monitoring",
    "Gateway failure rate exceeds 5 percent."
)

alert(
    "High Gateway Latency",
    "gateway-latency",
    """(
      histogram_quantile(
        0.95,
        sum by (le) (
          rate(gateway_duration_seconds_bucket[5m])
        )
      ) > bool 2
    ) and (
      sum(increase(gateway_requests_total[5m])) >= 20
    )""",
    "warning", "2m", "gateway-monitoring",
    "Gateway P95 latency exceeds two seconds."
)

alert(
    "High Hold Expiry Spike",
    "hold-expiry",
    "sum(increase(hold_expired_total[5m])) > bool 10",
    "warning", "1m", "financial-impact",
    "More than ten holds expired in five minutes."
)

config = {
    "apiVersion": 1,
    "groups": [{
        "orgId": 1,
        "name": "Mumbai Local SRE Alerts",
        "folder": "Mumbai Local Tracker",
        "interval": "1m",
        "rules": rules
    }]
}

output = (
    Path(__file__).parent
    / "provisioning"
    / "alerting"
    / "alerts.json"
)

output.parent.mkdir(parents=True, exist_ok=True)
output.write_text(json.dumps(config, indent=2))

print("Prometheus UID:", uid)
print("Created:", output)
print("All five draft alert rules generated.")

from finalize_grafana import run as finalize
finalize()
