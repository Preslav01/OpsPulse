"""Verify an outage and recovery using the dedicated local Compose demo service."""
import base64
import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request


def get_json(url, headers=None):
    request = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(request, timeout=3) as response:
        return json.load(response)


def wait_for(label, predicate, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                print(f"PASS: {label}", flush=True)
                return
        except (OSError, ValueError, KeyError) as error:
            last_error = str(error)
        else:
            last_error = "condition not yet met"
        time.sleep(2)
    raise RuntimeError(f"Timed out: {label} ({last_error})")


def readiness(expected):
    try:
        with urllib.request.urlopen("http://127.0.0.1:9108/readyz", timeout=3) as response:
            return response.status == expected
    except urllib.error.HTTPError as error:
        return error.code == expected


def prometheus_values(expected):
    query = urllib.parse.urlencode({"query": "opspulse_check_up"})
    data = get_json(f"http://127.0.0.1:9090/api/v1/query?{query}")
    results = data["data"]["result"]
    by_check = {row["metric"]["check"]: float(row["value"][1]) for row in results}
    return by_check == {"demo-site": expected, "demo-port": expected}


def fresh_metrics():
    data = get_json("http://127.0.0.1:9108/status")
    return data["fresh"] and data["cycles"] > 0 and all(c["attempts"] >= 1 for c in data["checks"])


def result_counters_present():
    query = urllib.parse.urlencode({"query": "opspulse_check_results_total"})
    data = get_json(f"http://127.0.0.1:9090/api/v1/query?{query}")
    results = data["data"]["result"]
    observed = {(row["metric"]["check"], row["metric"]["outcome"]): float(row["value"][1]) for row in results}
    return all(observed.get((check, outcome), 0) > 0
               for check in ("demo-site", "demo-port") for outcome in ("success", "failure"))


def fired_service_alerts(expected):
    data = get_json("http://127.0.0.1:9090/api/v1/alerts")
    alerts = {a["labels"]["check"] for a in data["data"]["alerts"]
              if a["labels"].get("alertname") == "OpsPulseServiceDown"
              and a["state"] == "firing"}
    return alerts == expected


def dashboard_present(password):
    token = base64.b64encode(f"admin:{password}".encode()).decode()
    data = get_json("http://127.0.0.1:3000/api/dashboards/uid/opspulse-overview",
                    {"Authorization": f"Basic {token}"})
    dashboard = data["dashboard"]
    return dashboard["uid"] == "opspulse-overview" and len(dashboard["panels"]) == 6


def main():
    password = os.environ.get("OPSPULSE_GRAFANA_PASSWORD")
    if not password:
        raise RuntimeError("Set OPSPULSE_GRAFANA_PASSWORD to the password used to start the stack")
    wait_for("Initial service readiness", lambda: readiness(200))
    wait_for("Prometheus sees two healthy checks", lambda: prometheus_values(1))
    wait_for("Grafana dashboard is provisioned", lambda: dashboard_present(password))
    try:
        subprocess.run(["docker", "compose", "stop", "demo"], check=True)
        wait_for("Outage detected by readiness endpoint", lambda: readiness(503))
        wait_for("Prometheus sees two failed checks", lambda: prometheus_values(0))
        wait_for("Both service outage alerts are firing", lambda: fired_service_alerts({"demo-site", "demo-port"}))
    finally:
        subprocess.run(["docker", "compose", "start", "demo"], check=True)
    wait_for("Service readiness recovered", lambda: readiness(200))
    wait_for("Prometheus sees both checks recovered", lambda: prometheus_values(1))
    wait_for("Both service outage alerts have resolved", lambda: fired_service_alerts(set()))
    wait_for("Snapshot freshness and attempts reported", fresh_metrics)
    wait_for("Prometheus records success and failure counters", result_counters_present)


if __name__ == "__main__":
    main()
