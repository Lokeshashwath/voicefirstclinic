"""Load test for the Clinical Copilot API (Phase 6.6). Synthetic data only; run it against a test stack with the
development AI mocks, never against production or real vendor keys.

    cd apps/api
    # a separate API with mocks, inline jobs and raised rate limits, e.g. on port 8011:
    AI_ASR_PROVIDER=mock AI_MT_PROVIDER=mock AI_TTS_PROVIDER=mock AI_LANGID_PROVIDER=mock AI_LLM_PROVIDER=mock \
      AI_EXTRACTION_PROVIDER=mock SARVAM_API_KEY= ANTHROPIC_API_KEY= JOB_RUNNER=inline SIGNUP_PLAN=enterprise \
      RATE_LIMIT_REGISTER_PER_HOUR=1000 RATE_LIMIT_AUTH_STRICT_PER_MINUTE=1000 \
      uv run uvicorn app.main:app --port 8011 --workers 2
    uv run python ../../infra/load/loadtest.py --base http://127.0.0.1:8011 --users 5,20,40 --seconds 30

Scenarios per virtual user (each its own consultation / prescription, one shared organization per run):
  translate  - text turns through the live translator (MT, protection, back-translation, metering)
  prescribe  - typed dictation parsed into a prescription (LLM mock, matching, checks)
  search     - patient search
Prints p50/p95/p99 latency, throughput and error rate per scenario and concurrency level.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx

PASSWORD = "Correct-Horse-Battery-42"
MAILPIT = "http://127.0.0.1:8035"


@dataclass
class Stats:
    latencies: list[float] = field(default_factory=list)
    errors: int = 0
    statuses: dict[int, int] = field(default_factory=dict)
    first: float | None = None
    last: float = 0.0

    def add(self, seconds: float, status: int) -> None:
        now = time.monotonic()
        self.first = min(self.first, now - seconds) if self.first is not None else now - seconds
        self.last = max(self.last, now)
        self.statuses[status] = self.statuses.get(status, 0) + 1
        if status >= 400:
            self.errors += 1
        else:
            self.latencies.append(seconds)

    def summary(self) -> dict[str, Any]:
        """Throughput over the measured window: first request sent to last response received."""
        lat = sorted(self.latencies)
        wall = (self.last - self.first) if self.first is not None else 0.0

        def pct(p: float) -> float | None:
            return round(lat[min(len(lat) - 1, int(p * len(lat)))] * 1000, 1) if lat else None

        total = len(lat) + self.errors
        return {
            "requests": total,
            "rps": round(total / wall, 1) if wall else 0,
            "p50_ms": pct(0.50),
            "p95_ms": pct(0.95),
            "p99_ms": pct(0.99),
            "mean_ms": round(statistics.fmean(lat) * 1000, 1) if lat else None,
            "error_rate": round(self.errors / total, 4) if total else 0,
            "statuses": self.statuses,
        }


async def _token_from_mailpit(client: httpx.AsyncClient, to: str) -> str:
    import re

    for _ in range(40):
        r = await client.get(f"{MAILPIT}/api/v1/search", params={"query": f'to:"{to}"'})
        msgs = r.json().get("messages", [])
        if msgs:
            body = (await client.get(f"{MAILPIT}/api/v1/message/{msgs[0]['ID']}")).json()["Text"]
            m = re.search(r"token=([A-Za-z0-9_\-]+)", body)
            if m:
                return m.group(1)
        await asyncio.sleep(0.5)
    raise RuntimeError("no verification email (is Mailpit running?)")


async def setup(base: str) -> dict[str, str]:
    async with httpx.AsyncClient(base_url=base, timeout=30) as c:
        email = f"load.{uuid.uuid4().hex[:10]}@example.com"
        r = await c.post("/api/v1/auth/register", json={"full_name": "Dr Load Synthetic", "email": email, "password": PASSWORD, "organization_name": "Load Test Clinic"})
        r.raise_for_status()
        token = await _token_from_mailpit(c, email)
        (await c.post("/api/v1/auth/verify-email", json={"token": token})).raise_for_status()
        r = await c.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
        r.raise_for_status()
        return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _patient(c: httpx.AsyncClient, h: dict[str, str]) -> str:
    r = await c.post("/api/v1/patients", headers=h, json={"given_name": f"Load{random.randint(1, 10**6)}", "family_name": "Synthetic", "date_of_birth": "1980-01-01", "gender": "female"})
    r.raise_for_status()
    return str(r.json()["id"])


async def translate_user(c: httpx.AsyncClient, h: dict[str, str], stats: Stats, until: float) -> None:
    pid = await _patient(c, h)
    r = await c.post("/api/v1/consultations", headers=h, json={"patient_id": pid, "doctor_language": "en", "patient_language": "hi"})
    r.raise_for_status()
    cons = r.json()
    await c.post(f"/api/v1/consultations/{cons['id']}/consent", headers=h, json={"granted": True, "language_presented": "hi"})
    (await c.post(f"/api/v1/consultations/{cons['id']}/start", headers=h)).raise_for_status()
    sid = cons["translation_session_id"]
    lines = ["I have had a fever for three days.", "Take paracetamol 650 mg twice daily after food.", "Any allergies to medicines?"]
    while time.monotonic() < until:
        t0 = time.monotonic()
        r = await c.post(f"/api/v1/translation/sessions/{sid}/text", headers=h, json={"speaker_role": random.choice(["doctor", "patient"]), "text": random.choice(lines)})
        stats.add(time.monotonic() - t0, r.status_code)


async def prescribe_user(c: httpx.AsyncClient, h: dict[str, str], stats: Stats, until: float) -> None:
    pid = await _patient(c, h)
    while time.monotonic() < until:
        rx = (await c.post("/api/v1/prescriptions", headers=h, json={"patient_id": pid})).json()
        t0 = time.monotonic()
        r = await c.post(f"/api/v1/prescriptions/{rx['id']}/dictation", headers={**h, "If-Match": f'"{rx["current_version"]}"'}, json={"text": "Paracetamol 650 mg one tablet twice daily after food for three days"})
        stats.add(time.monotonic() - t0, r.status_code)


async def search_user(c: httpx.AsyncClient, h: dict[str, str], stats: Stats, until: float) -> None:
    while time.monotonic() < until:
        t0 = time.monotonic()
        r = await c.get("/api/v1/patients", headers=h, params={"q": "Synthetic", "limit": 25})
        stats.add(time.monotonic() - t0, r.status_code)


SCENARIOS = {"translate": translate_user, "prescribe": prescribe_user, "search": search_user}


async def run(base: str, users: int, seconds: int, scenario: str, headers: dict[str, str]) -> dict[str, Any]:
    stats = Stats()
    limits = httpx.Limits(max_connections=users * 2, max_keepalive_connections=users * 2)
    async with httpx.AsyncClient(base_url=base, timeout=60, limits=limits) as c:
        until = time.monotonic() + seconds
        await asyncio.gather(*(SCENARIOS[scenario](c, headers, stats, until) for _ in range(users)), return_exceptions=True)
    return {"scenario": scenario, "users": users, "seconds": seconds, **stats.summary()}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8011")
    ap.add_argument("--users", default="5,20")
    ap.add_argument("--seconds", type=int, default=30)
    ap.add_argument("--scenarios", default="search,translate,prescribe")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    if any(h in args.base for h in ("prod", "clinicalcopilot.in")):
        raise SystemExit("Refusing: load tests run against test stacks only.")
    headers = await setup(args.base)
    results = []
    for scenario in args.scenarios.split(","):
        for users in (int(u) for u in args.users.split(",")):
            res = await run(args.base, users, args.seconds, scenario, headers)
            print(json.dumps(res))
            results.append(res)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)


if __name__ == "__main__":
    asyncio.run(main())
