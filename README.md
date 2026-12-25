# OpsPulse

[![CI](https://github.com/Preslav01/OpsPulse/actions/workflows/ci.yml/badge.svg)](https://github.com/Preslav01/OpsPulse/actions/workflows/ci.yml) [![MIT license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

A small, dependency-free Python monitoring toolkit for students, developers and teams learning CI/CD. Probe HTTP services and TCP ports, fail a deployment gate if a service is unavailable, or monitor a lab stack with Prometheus and Grafana.

## What it does

- Runs configured HTTP and TCP checks concurrently, with per-check timeouts.
- Validates configuration offline and supports bounded, per-check retries.
- Tracks freshness, completed cycles and success/failure counters; logs state transitions.
- Checks exact HTTP status codes (redirects are not followed).
- Reports pass/fail, elapsed time and diagnostic messages; supports text, JSON and Prometheus formats.
- Returns exit code **0** when all checks pass, **1** when a check fails, and **2** for configuration or startup errors.
- Exposes periodic results via an HTTP exporter and supports GitHub Actions, Jenkins and Docker Compose.

## Install the CLI

From a checked-out copy of the repository, using Python 3.11 or newer:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
opspulse --version
opspulse validate examples/local.toml
```

The CLI has no third-party runtime dependencies. CI also builds a wheel and installs it into a clean environment. Download it from the Actions run artifacts if you want to test the packaged CLI. On Windows, activate the virtual environment with its Scripts activation command.

## Quick start (Python 3.11+)

Clone the repository or extract its archive, then open a terminal in the project directory.
Start a local demonstration service:

```bash
python3 -m http.server 8000
```

In a second terminal:

```bash
python3 -m opspulse check examples/local.toml
python3 -m opspulse check examples/local.toml --format json
python3 -m opspulse serve examples/local.toml
```

Inspect the exporter at http://127.0.0.1:9108/metrics or http://127.0.0.1:9108/status. Stop the demonstration service and observe the failed checks on the next cycle.

## Docker / Prometheus / Grafana lab

Requires Docker and the Compose plugin.

```bash
export OPSPULSE_GRAFANA_PASSWORD='replace-with-a-strong-local-password'
docker compose up --build -d
docker compose ps
curl http://127.0.0.1:9108/metrics
```

Open Prometheus at http://127.0.0.1:9090 and run the query `opspulse_check_up`. Open the provisioned [Grafana dashboard](http://127.0.0.1:3000/d/opspulse-overview) and sign in as `admin` with the password you selected. It shows current successful and failed checks, success percentage, snapshot freshness, availability history, and latency history. All published ports are bound to loopback. Use a unique password and do not expose this teaching stack to the internet.

To run the automated incident exercise from the repository directory while the stack is running:

```bash
python3 scripts/incident_demo.py
```

It verifies the initial state, provisioned dashboard, outage detection, Prometheus samples, firing alerts, resolved alerts after recovery, and success/failure counters. Prometheus evaluates the rules locally: sustained service failures (10 seconds) and exporter scrape failures (15 seconds), and missing or stale probe results (30 seconds). Inspect the Alerts page at http://127.0.0.1:9090/alerts. No external notifications or Alertmanager are configured. It temporarily stops only the Compose `demo` container and restarts it afterward. Never run it against a production Compose project.

Demonstrate an incident:

```bash
docker compose stop demo
# After the next polling cycle, inspect /readyz (503) and the metric (0).
curl -i http://127.0.0.1:9108/readyz
docker compose start demo
# Wait for the next polling cycle; both probes should recover.
docker compose down
```

## Configuration

```toml
interval = 15
stale_after = 120

[[checks]]
name = "web"
kind = "http"
target = "https://example.org/"
expected_status = 200
timeout = 3
retries = 2
retry_delay = 0.5

[[checks]]
name = "database-port"
kind = "tcp"
target = "localhost:5432"
timeout = 2
```

Retries default to zero (up to five); each retry waits the configured delay (0.5 seconds by default). Elapsed time includes retries and delays. Set `stale_after` above the interval and expected worst-case cycle duration; the default is the greater of 120 seconds or three times the interval.

Supply one to 100 checks with unique names. Timeouts use seconds. The exporter waits the configured interval after finishing each cycle; it is not a fixed-rate scheduler. TCP checks verify connectivity only, not application-level correctness. DNS resolution and operating system networking may exceed the per-socket timeout.

## Exporter endpoints

| Path | Meaning |
| --- | --- |
| /healthz | Exporter process is responding |
| /readyz | 200 after all checks pass; 503 before the first result, when results are stale or when a check fails |
| /status | JSON snapshot with outcome, attempts, freshness, age and completed cycle count |
| /metrics | Prometheus gauges and process-local counters; available before the first cycle |

The exporter is intended for trusted local networks. It has no authentication or TLS listener. The CLI binds to loopback by default. Do not expose it directly to the internet; /status can reveal target URLs and diagnostic details. Keep credentials and secrets out of configuration files and URLs.

## Operational metrics

| Metric | Meaning |
| --- | --- |
| `opspulse_check_up` | Latest completed check outcome (1 or 0) |
| `opspulse_check_duration_seconds` | Latest total probe duration, including retries |
| `opspulse_check_attempts` | Attempts made for the latest check |
| `opspulse_check_results_total` | Final outcomes by check and success/failure label |
| `opspulse_snapshot_fresh` | 1 when a recent completed cycle exists, otherwise 0 |
| `opspulse_snapshot_age_seconds` | Age of the latest completed cycle |
| `opspulse_cycles_total` | Number of finished cycles |
| `opspulse_cycle_duration_seconds` | Duration of the latest completed cycle |

Counters reset on restart. A failed retry that later succeeds counts as one successful final outcome. During a stuck cycle, previous check gauges are preserved for diagnosis, but readiness fails once they become stale.

See [the incident runbook](docs/runbook.md) for troubleshooting and PromQL examples.

## CI/CD

Tests use Python's built-in unittest module:

```bash
python3 -m unittest discover -s tests -v
```

GitHub Actions runs tests on Python 3.11–3.13, builds the container, and runs an integrated Compose incident/recovery exercise using the Prometheus and Grafana APIs. A Jenkinsfile provides test, image build and container smoke-test stages; the Jenkins agent needs Python 3.11+ and access to a Docker daemon. The tests use loopback services and do not require external service availability.

For deployment gating, run `python3 -m opspulse check checks.toml` after deployment. A nonzero exit code fails the pipeline step.

## Scope and status

Version 0.4.0 is an early educational release, not an enterprise monitoring platform. Checks are static, with no persistent history outside the demo Prometheus container, external alert notifications, exporter authentication, distributed agents or service-level guarantees. Planned improvements include external notification routing and richer checks. Contributions are welcome, especially reproducible bug reports and tests.

## Feedback and adoption

If you try OpsPulse, please open an issue using the feedback template and tell us what environment you used, what worked, and what should improve. Do not share internal hostnames, tokens or logs containing sensitive information. Actual feedback helps prioritize work.

## License

MIT. See LICENSE.
