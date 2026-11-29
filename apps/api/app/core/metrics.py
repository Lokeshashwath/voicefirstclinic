"""Prometheus metrics (text exposition format 0.0.4), standard library only.

Request counters and latency histograms are collected in-process by the middleware; business gauges (sync
backlog, AI errors) are read from the database at scrape time. ``/metrics`` answers only on the internal
network or with the METRICS_TOKEN, and never exposes PHI: labels are methods, paths with ids replaced, and
status codes. With several API workers each process reports its own counters; Prometheus sums them.
"""

from __future__ import annotations

import ipaddress
import re
import threading
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import get_engine

BUCKETS = (0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
_lock = threading.Lock()
_requests: dict[tuple[str, str, str], int] = defaultdict(int)
_latency: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0] * (len(BUCKETS) + 1))
_latency_sum: dict[tuple[str, str], float] = defaultdict(float)
_started = time.time()
_ID = re.compile(
    r"/(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|\d+|[A-Za-z0-9_-]{24,})(?=/|$)"
)


def _route_template(request: Request) -> str:
    """The URL path with ids replaced by {id}: bounded label values that never contain record identifiers."""
    if request.scope.get("route") is None:
        return "unmatched"
    return _ID.sub("/{id}", request.url.path)


async def metrics_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    started = time.perf_counter()
    response = await call_next(request)
    elapsed = time.perf_counter() - started
    route = _route_template(request)
    if route != "/metrics":
        key = (request.method, route)
        with _lock:
            _requests[(request.method, route, str(response.status_code))] += 1
            buckets = _latency[key]
            for i, bound in enumerate(BUCKETS):
                if elapsed <= bound:
                    buckets[i] += 1
            buckets[-1] += 1
            _latency_sum[key] += elapsed
    return response


def _allowed(request: Request) -> bool:
    token = get_settings().metrics_token
    if token and request.headers.get("authorization") == f"Bearer {token}":
        return True
    host = request.client.host if request.client else ""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host == "testclient"
    return ip.is_loopback or ip.is_private


def _esc(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


async def _business_gauges() -> list[str]:
    lines: list[str] = []
    async with get_engine().connect() as conn:
        jobs = (
            await conn.execute(text("SELECT status, count(*) FROM synchronization_jobs GROUP BY status"))
        ).all()
        ai = (
            await conn.execute(
                text(
                    "SELECT capability, outcome, count(*) FROM ai_usage_records "
                    "WHERE created_at > now() - interval '15 minutes' GROUP BY capability, outcome"
                )
            )
        ).all()
    lines += ["# HELP cc_sync_jobs EHR sync jobs by status (all organizations).", "# TYPE cc_sync_jobs gauge"]
    lines += [f'cc_sync_jobs{{status="{_esc(str(s))}"}} {int(n)}' for s, n in jobs]
    lines += [
        "# HELP cc_ai_calls_15m AI provider calls in the last 15 minutes.",
        "# TYPE cc_ai_calls_15m gauge",
    ]
    lines += [
        f'cc_ai_calls_15m{{capability="{_esc(str(c))}",outcome="{_esc(str(o))}"}} {int(n)}' for c, o, n in ai
    ]
    return lines


async def metrics_endpoint(request: Request) -> Response:
    if not _allowed(request):
        return Response(status_code=404)
    lines = [
        "# HELP cc_up 1 while the API process is serving.",
        "# TYPE cc_up gauge",
        "cc_up 1",
        "# HELP cc_process_start_time_seconds Process start time.",
        "# TYPE cc_process_start_time_seconds gauge",
        f"cc_process_start_time_seconds {_started:.0f}",
        "# HELP cc_http_requests_total HTTP requests by method, route template and status.",
        "# TYPE cc_http_requests_total counter",
    ]
    with _lock:
        for (method, route, status), n in sorted(_requests.items()):
            lines.append(
                f'cc_http_requests_total{{method="{method}",route="{_esc(route)}",status="{status}"}} {n}'
            )
        lines += [
            "# HELP cc_http_request_duration_seconds Request latency.",
            "# TYPE cc_http_request_duration_seconds histogram",
        ]
        for (method, route), buckets in sorted(_latency.items()):
            labels = f'method="{method}",route="{_esc(route)}"'
            for bound, count in zip(BUCKETS, buckets, strict=False):
                lines.append(f'cc_http_request_duration_seconds_bucket{{{labels},le="{bound}"}} {count}')
            lines.append(f'cc_http_request_duration_seconds_bucket{{{labels},le="+Inf"}} {buckets[-1]}')
            lines.append(
                f"cc_http_request_duration_seconds_sum{{{labels}}} {_latency_sum[(method, route)]:.6f}"
            )
            lines.append(f"cc_http_request_duration_seconds_count{{{labels}}} {buckets[-1]}")
    try:
        lines += await _business_gauges()
        lines += [
            "# HELP cc_database_up 1 if the database answered the scrape.",
            "# TYPE cc_database_up gauge",
            "cc_database_up 1",
        ]
    except Exception:
        lines += ["# TYPE cc_database_up gauge", "cc_database_up 0"]
    return Response("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")
