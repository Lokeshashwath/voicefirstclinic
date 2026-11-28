"""Phase 6.4: per-organization AI provider settings (validated, plan-gated) and organization reports."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.ai.interfaces.common import Capability
from app.ai.registry import _ADAPTERS, register_adapter
from app.ai.service import AICallContext, call
from app.core.db import get_sessionmaker, set_tenant
from tests.conftest import Account
from tests.integration.test_billing import _set_plan, platform  # noqa: F401  (fixture)
from tests.integration.test_history import _signed_rx
from tests.integration.test_prescriptions import _patient, _ready_to_sign

API = "/api/v1"


async def test_provider_settings_are_validated_and_plan_gated(doctor: Account, platform: Account) -> None:  # noqa: F811
    opts = (await doctor.client.get(f"{API}/admin/ai-providers", headers=doctor.headers)).json()
    assert "sarvam" in opts["approved"]["asr"] and "mock" in opts["approved"]["llm"]  # mock: development only
    r = await doctor.client.put(
        f"{API}/admin/ai-providers",
        headers=doctor.headers,
        json={"settings": [{"capability": "asr", "language_or_task": "kn", "provider": "sarvam"}]},
    )
    assert r.status_code == 200 and r.json()["settings"][0]["provider"] == "sarvam"
    r = await doctor.client.put(
        f"{API}/admin/ai-providers",
        headers=doctor.headers,
        json={"settings": [{"capability": "llm", "provider": "some-unevaluated-model"}]},
    )
    assert r.status_code == 400 and "not an approved provider" in r.json()["detail"]
    r = await doctor.client.put(
        f"{API}/admin/ai-providers",
        headers=doctor.headers,
        json={"settings": [{"capability": "asr", "language_or_task": "xx", "provider": "sarvam"}]},
    )
    assert r.status_code == 400
    await _set_plan(platform, doctor.org_id, "hospital", status="active")
    r = await doctor.client.put(f"{API}/admin/ai-providers", headers=doctor.headers, json={"settings": []})
    assert r.status_code == 403 and r.json()["code"] == "plan_required"


async def test_override_changes_the_provider_used(doctor: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.ai.adapters.mock import MockLLM
    from app.core.config import get_settings

    if (Capability.LLM, "testprov") not in _ADAPTERS:

        @register_adapter(Capability.LLM, "testprov")
        class _TestProvider(MockLLM):  # a stand-in for an evaluated vendor
            pass

    monkeypatch.setattr(get_settings(), "ai_override_approved", "llm:testprov")
    r = await doctor.client.put(
        f"{API}/admin/ai-providers",
        headers=doctor.headers,
        json={"settings": [{"capability": "llm", "language_or_task": "rx_parse", "provider": "testprov"}]},
    )
    assert r.status_code == 200, r.text

    used: list[str] = []

    async def op(provider: Any) -> Any:
        used.append(type(provider).__name__)
        task, schema, inputs = _args()
        return await provider.generate_structured(task, schema, inputs)

    org = uuid.UUID(doctor.org_id)
    async with get_sessionmaker()() as session:
        await set_tenant(session, org)
        ctx = AICallContext(organization_id=org, session=session, task="rx_parse")
        await call(Capability.LLM, op, ctx=ctx, key="rx_parse")
        await call(
            Capability.LLM,
            op,
            ctx=AICallContext(organization_id=org, session=session, task="scribe_extract"),
            key="scribe_extract",
        )
        await session.rollback()
    assert used == ["_TestProvider", "MockLLM"]  # only the configured task is overridden


def _args() -> tuple[Any, ...]:
    from pydantic import BaseModel

    from app.ai.interfaces import LLMInputs

    class Out(BaseModel):
        ok: bool = True

    return ("rx_parse", Out, LLMInputs(instructions="test", mock_output={"ok": True}))


async def test_report_summary(doctor: Account, other_org_doctor: Account) -> None:
    await _ready_to_sign(doctor)
    await _signed_rx(doctor, (await _patient(doctor))["id"])
    r = await doctor.client.get(f"{API}/reports/summary", headers=doctor.headers)
    assert r.status_code == 200, r.text
    rep = r.json()
    rx = next(t for t in rep["turnaround"] if t["document"] == "prescription")
    assert rx["approved"] == 1 and rx["median_minutes"] is not None
    assert any(u["capability"] == "llm" and u["mock_calls"] == u["calls"] for u in rep["ai_usage"])
    assert rep["translation"]["translations"] == 0 and rep["translation"]["warning_rate"] is None
    theirs = (
        await other_org_doctor.client.get(f"{API}/reports/summary", headers=other_org_doctor.headers)
    ).json()
    assert all(t["approved"] == 0 for t in theirs["turnaround"]) and theirs["ai_usage"] == []
    bad = await doctor.client.get(
        f"{API}/reports/summary", headers=doctor.headers, params={"since": "2020-01-01T00:00:00Z"}
    )
    assert bad.status_code == 400
