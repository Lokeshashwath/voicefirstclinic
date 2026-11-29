"""Phase 6.7: /metrics for monitoring. Internal only, no PHI in labels."""

from __future__ import annotations

from httpx import ASGITransport, AsyncClient

from tests.conftest import Account


async def test_metrics_exposes_counters_and_business_gauges(doctor: Account, app: object) -> None:
    await doctor.client.get("/api/v1/patients", headers=doctor.headers)
    async with AsyncClient(
        transport=ASGITransport(app=app, client=("10.0.0.5", 5000)), base_url="http://internal"
    ) as c:  # type: ignore[arg-type]
        r = await c.get("/metrics")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    body = r.text
    assert 'cc_http_requests_total{method="GET",route="/api/v1/patients",status="200"}' in body
    assert "cc_http_request_duration_seconds_bucket" in body and "cc_database_up 1" in body
    assert doctor.email not in body  # route templates only, never values


async def test_metrics_hidden_from_the_internet(app: object) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app, client=("8.8.8.8", 5000)), base_url="http://public"
    ) as c:  # type: ignore[arg-type]
        assert (await c.get("/metrics")).status_code == 404
