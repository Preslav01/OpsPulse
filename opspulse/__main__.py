"""Command line and HTTP exporter."""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__
from .core import json_report, load_config, prometheus_report, run_checks, text_report

LOG = logging.getLogger("opspulse")


@dataclass(frozen=True)
class Cycle:
    results: tuple
    completed_at: float
    completed_monotonic: float
    totals: tuple
    cycles: int
    duration: float


class Snapshot:
    def __init__(self, stale_after=120.0):
        self.lock = threading.Lock()
        self.cycle = None
        self.stale_after = stale_after

    def get(self):
        with self.lock:
            return self.cycle

    def update(self, results, duration=0.0):
        results = tuple(results)
        with self.lock:
            previous = self.cycle
            counts = dict(previous.totals) if previous else {}
            for r in results:
                key = (r.name, r.kind, "success" if r.ok else "failure")
                counts[key] = counts.get(key, 0) + 1
            self.cycle = Cycle(results, time.time(), time.monotonic(),
                               tuple(sorted(counts.items())),
                               previous.cycles + 1 if previous else 1, duration)

    def fresh(self, cycle, age=None):
        return cycle is not None and (time.monotonic() - cycle.completed_monotonic
                                      if age is None else age) <= self.stale_after


def monitor_metrics(cycle, fresh, age):
    lines = [
        "# HELP opspulse_snapshot_fresh Whether the latest completed probe cycle is fresh.",
        "# TYPE opspulse_snapshot_fresh gauge",
        f"opspulse_snapshot_fresh {int(fresh)}",
        "# HELP opspulse_cycles_total Completed probe cycles since process start.",
        "# TYPE opspulse_cycles_total counter",
        f"opspulse_cycles_total {cycle.cycles if cycle else 0}",
    ]
    if cycle:
        lines += [
            "# HELP opspulse_snapshot_age_seconds Seconds since the latest completed probe cycle.",
            "# TYPE opspulse_snapshot_age_seconds gauge",
            f"opspulse_snapshot_age_seconds {age:.3f}",
            "# HELP opspulse_cycle_duration_seconds Duration of the latest probe cycle.",
            "# TYPE opspulse_cycle_duration_seconds gauge",
            f"opspulse_cycle_duration_seconds {cycle.duration:.5f}",
            "# HELP opspulse_check_results_total Completed check results by outcome since process start.",
            "# TYPE opspulse_check_results_total counter",
        ]
        counts = dict(cycle.totals)
        for r in cycle.results:
            for outcome in ("success", "failure"):
                key = (r.name, r.kind, outcome)
                lines.append(f'opspulse_check_results_total{{check="{r.name}",kind="{r.kind}",outcome="{outcome}"}} {counts.get(key, 0)}')
    return "\n".join(lines) + "\n" + (prometheus_report(cycle.results) if cycle else "")


def create_server(host, port, snapshot):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            cycle = snapshot.get()
            age = max(0, time.monotonic() - cycle.completed_monotonic) if cycle else None
            fresh = snapshot.fresh(cycle, age)
            if self.path == "/healthz":
                body, status, content_type = "ok\n", 200, "text/plain"
            elif self.path == "/metrics":
                body, status, content_type = monitor_metrics(cycle, fresh, age), 200, "text/plain; version=0.0.4"
            elif self.path in ("/readyz", "/status"):
                if cycle is None:
                    body, status, content_type = "no completed check cycle\n", 503, "text/plain"
                elif self.path == "/status":
                    body = json_report(cycle.results, fresh=fresh, completed_at=cycle.completed_at,
                                       age_seconds=round(age, 3), cycles=cycle.cycles)
                    status, content_type = 200, "application/json"
                elif not fresh:
                    body, status, content_type = "probe snapshot stale\n", 503, "text/plain"
                else:
                    ok = all(r.ok for r in cycle.results)
                    body, status, content_type = ("ready\n", 200, "text/plain") if ok else ("checks failed\n", 503, "text/plain")
            else:
                body, status, content_type = "not found\n", 404, "text/plain"
            payload = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt, *args):
            pass

    return ThreadingHTTPServer((host, port), Handler)


def serve(config, host, port):
    snapshot = Snapshot(config.stale_after)
    stop = threading.Event()
    server = create_server(host, port, snapshot)

    def poll():
        previous = {}
        while not stop.is_set():
            start = time.monotonic()
            results = run_checks(config)
            snapshot.update(results, time.monotonic() - start)
            for result in results:
                if previous.get(result.name) != result.ok:
                    LOG.log(logging.INFO if result.ok else logging.WARNING,
                            "check=%s state=%s attempts=%d", result.name,
                            "up" if result.ok else "down", result.attempts)
                previous[result.name] = result.ok
            stop.wait(config.interval)

    worker = threading.Thread(target=poll, daemon=True)
    worker.start()
    print(f"OpsPulse listening on {host}:{server.server_port}", flush=True)
    # Container termination should leave the HTTP listener cleanly closed.
    previous_handler = None
    if threading.current_thread() is threading.main_thread():
        def terminate(signum, frame):
            raise KeyboardInterrupt
        previous_handler = signal.signal(signal.SIGTERM, terminate)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
        if previous_handler is not None:
            signal.signal(signal.SIGTERM, previous_handler)


def main(argv=None):
    parser = argparse.ArgumentParser(description="HTTP and TCP service health checks")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("validate", help="Validate a configuration without contacting targets")
    validate.add_argument("config")
    check = sub.add_parser("check", help="Run checks once; exit 1 if any fail")
    check.add_argument("config")
    check.add_argument("--format", choices=["text", "json", "prometheus"], default="text")
    monitor = sub.add_parser("serve", help="Run recurring probes and expose monitoring endpoints")
    monitor.add_argument("config")
    monitor.add_argument("--host", default="127.0.0.1")
    monitor.add_argument("--port", type=int, default=9108)
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        if args.command == "validate":
            print(f"Valid configuration: {len(config.checks)} checks")
            return 0
        if args.command == "serve":
            logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
            serve(config, args.host, args.port)
            return 0
        results = run_checks(config)
        formatter = {"text": text_report, "json": json_report, "prometheus": prometheus_report}[args.format]
        print(formatter(results).rstrip())
        return int(not all(r.ok for r in results))
    except (OSError, ValueError, OverflowError) as error:
        print(f"OpsPulse: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
