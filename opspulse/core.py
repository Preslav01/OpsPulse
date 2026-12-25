"""Configuration, probes and metric formatting."""
from __future__ import annotations

import concurrent.futures
import json
import math
import re
import socket
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Check:
    name: str
    kind: str
    target: str
    timeout: float = 3.0
    expected_status: int = 200
    retries: int = 0
    retry_delay: float = 0.5


@dataclass(frozen=True)
class Result:
    name: str
    kind: str
    target: str
    ok: bool
    elapsed_ms: float
    detail: str
    attempts: int = 1


@dataclass(frozen=True)
class Config:
    checks: tuple[Check, ...]
    interval: float = 15.0
    stale_after: float = 120.0


def positive_number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a positive number")
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive finite number")
    return float(value)


def tcp_address(target):
    url = urllib.parse.urlsplit("tcp://" + target)
    if not url.hostname or url.username or url.password or url.path or url.query or url.fragment:
        raise ValueError("TCP target must be host:port or [IPv6]:port")
    if not url.port or not 1 <= url.port <= 65535:
        raise ValueError("TCP port must be between 1 and 65535")
    return url.hostname, url.port


def load_config(path):
    with Path(path).open("rb") as file:
        data = tomllib.load(file)
    unknown = set(data) - {"interval", "checks", "stale_after"}
    if unknown:
        raise ValueError(f"Unknown settings: {', '.join(sorted(unknown))}")
    interval = positive_number(data.get("interval", 15), "interval")
    stale_after = positive_number(data.get("stale_after", max(120, interval * 3)), "stale_after")
    if stale_after <= interval:
        raise ValueError("stale_after must exceed interval")
    entries = data.get("checks")
    if not isinstance(entries, list) or not entries or len(entries) > 100:
        raise ValueError("Specify 1 to 100 [[checks]] entries")
    checks = []
    names = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Each check must be a table")
        unknown = set(entry) - {"name", "kind", "target", "timeout", "expected_status", "retries", "retry_delay"}
        if unknown:
            raise ValueError(f"Unknown check settings: {', '.join(sorted(unknown))}")
        name, kind, target = (entry.get(k) for k in ("name", "kind", "target"))
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", name):
            raise ValueError("Check name must be 1–80 letters, digits, dots, underscores or hyphens")
        if name in names:
            raise ValueError(f"Duplicate check name: {name}")
        names.add(name)
        if not isinstance(target, str) or not target or any(c.isspace() for c in target):
            raise ValueError(f"{name}: invalid target")
        if kind == "http":
            url = urllib.parse.urlsplit(target)
            if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
                raise ValueError(f"{name}: use an HTTP(S) URL without credentials")
            _ = url.port
        elif kind == "tcp":
            tcp_address(target)
            if "expected_status" in entry:
                raise ValueError(f"{name}: expected_status applies only to HTTP")
        else:
            raise ValueError(f"{name}: kind must be http or tcp")
        timeout = positive_number(entry.get("timeout", 3), "timeout")
        if timeout > 60:
            raise ValueError(f"{name}: timeout cannot exceed 60 seconds")
        status = entry.get("expected_status", 200)
        if type(status) is not int or not 100 <= status <= 599:
            raise ValueError(f"{name}: expected_status must be an HTTP status code")
        retries = entry.get("retries", 0)
        if type(retries) is not int or not 0 <= retries <= 5:
            raise ValueError(f"{name}: retries must be an integer from 0 to 5")
        retry_delay = positive_number(entry.get("retry_delay", 0.5), "retry_delay")
        if retry_delay > 30:
            raise ValueError(f"{name}: retry_delay cannot exceed 30 seconds")
        checks.append(Check(name, kind, target, timeout, status, retries, retry_delay))
    return Config(tuple(checks), interval, stale_after)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _probe_once(check):
    start = time.monotonic()
    try:
        if check.kind == "tcp":
            with socket.create_connection(tcp_address(check.target), timeout=check.timeout):
                ok, detail = True, "TCP connection established"
        else:
            request = urllib.request.Request(check.target, headers={"User-Agent": f"OpsPulse/{__version__}"})
            opener = urllib.request.build_opener(NoRedirect())
            try:
                with opener.open(request, timeout=check.timeout) as response:
                    status = response.status
            except urllib.error.HTTPError as error:
                status = error.code
                error.close()
            ok = status == check.expected_status
            detail = f"HTTP {status} (expected {check.expected_status})"
    except (OSError, ValueError, urllib.error.URLError, TimeoutError) as error:
        ok, detail = False, str(error)
    return Result(check.name, check.kind, check.target, ok,
                  round((time.monotonic() - start) * 1000, 2), detail)


def probe(check):
    """Retry failed attempts only; report total elapsed time including delays."""
    start = time.monotonic()
    for attempt in range(1, check.retries + 2):
        result = _probe_once(check)
        if result.ok or attempt == check.retries + 1:
            return Result(result.name, result.kind, result.target, result.ok,
                          round((time.monotonic() - start) * 1000, 2),
                          result.detail, attempt)
        time.sleep(check.retry_delay)


def run_checks(config):
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(config.checks))) as pool:
        return list(pool.map(probe, config.checks))


def json_report(results, **metadata):
    return json.dumps({"ok": bool(results) and all(r.ok for r in results),
                       "checks": [asdict(r) for r in results], **metadata}, indent=2)


def prometheus_report(results):
    lines = [
        "# HELP opspulse_check_up Latest probe success (1 or 0).",
        "# TYPE opspulse_check_up gauge",
    ]
    lines.extend(f'opspulse_check_up{{check="{r.name}",kind="{r.kind}"}} {int(r.ok)}' for r in results)
    lines += ["# HELP opspulse_check_duration_seconds Latest probe duration in seconds.",
              "# TYPE opspulse_check_duration_seconds gauge"]
    lines.extend(f'opspulse_check_duration_seconds{{check="{r.name}",kind="{r.kind}"}} {r.elapsed_ms / 1000:.5f}'
                 for r in results)
    lines += ["# HELP opspulse_check_attempts Attempts in the latest completed probe.",
              "# TYPE opspulse_check_attempts gauge"]
    lines.extend(f'opspulse_check_attempts{{check="{r.name}",kind="{r.kind}"}} {r.attempts}' for r in results)
    return "\n".join(lines) + "\n"


def text_report(results):
    return "\n".join(f"{'PASS' if r.ok else 'FAIL':4}  {r.name:20}  {r.elapsed_ms:8.2f} ms  {r.detail}"
                     for r in results)
