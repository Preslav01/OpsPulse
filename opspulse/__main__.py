"""Command line and HTTP exporter."""
from __future__ import annotations

import argparse
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__
from .core import json_report, load_config, prometheus_report, run_checks, text_report


class Snapshot:
    def __init__(self):
        self.lock = threading.Lock()
        self.results = None

    def get(self):
        with self.lock:
            return self.results

    def update(self, results):
        with self.lock:
            self.results = tuple(results)


def create_server(host, port, snapshot):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            results = snapshot.get()
            if self.path == "/healthz":
                body, status, content_type = "ok\n", 200, "text/plain"
            elif self.path in ("/readyz", "/metrics", "/status"):
                if results is None:
                    body, status, content_type = "no completed check cycle\n", 503, "text/plain"
                elif self.path == "/metrics":
                    body, status, content_type = prometheus_report(results), 200, "text/plain; version=0.0.4"
                elif self.path == "/status":
                    body, status, content_type = json_report(results), 200, "application/json"
                else:
                    ok = all(r.ok for r in results)
                    body, status, content_type = ("ready\n", 200, "text/plain") if ok else ("checks failed\n", 503, "text/plain")
            else:
                body, status, content_type = "not found\n", 404, "text/plain"
            payload = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt, *args):
            pass

    return ThreadingHTTPServer((host, port), Handler)


def serve(config, host, port):
    snapshot = Snapshot()
    stop = threading.Event()
    server = create_server(host, port, snapshot)

    def poll():
        while not stop.is_set():
            snapshot.update(run_checks(config))
            stop.wait(config.interval)

    worker = threading.Thread(target=poll, daemon=True)
    worker.start()
    print(f"OpsPulse listening on {host}:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="HTTP and TCP service health checks")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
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
        if args.command == "serve":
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
