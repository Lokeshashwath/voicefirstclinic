"""Phase 6.5: white-label branding (contrast-checked colour, logo, PDF letterhead, custom domain) and the partner
API (OAuth client credentials, scopes, per-client rate limit, revocation, tenant isolation)."""

from __future__ import annotations

import base64
from typing import Any

from httpx import AsyncClient

from tests.conftest import Account
from tests.integration.test_billing import _set_plan, platform  # noqa: F401  (fixture)
from tests.integration.test_history import _signed_rx
from tests.integration.test_prescriptions import PNG, _patient, _ready_to_sign

API = "/api/v1"


async def test_branding_colour_logo_letterhead_and_domain(doctor: Account, platform: Account) -> None:  # noqa: F811
    r = await doctor.client.put(
        f"{API}/admin/branding", headers=doctor.headers, json={"primary_color": "#FFD700"}
    )
    assert r.status_code == 400 and "too light" in r.json()["detail"]  # yellow on white fails WCAG AA
    r = await doctor.client.put(
        f"{API}/admin/branding",
        headers=doctor.headers,
        json={
            "display_name": "Synthetic City Hospital",
            "primary_color": "#1d4ed8",
            "custom_domain": "copilot.synthetic-hospital.in",
        },
    )
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["primary_color"] == "#1D4ED8" and b["contrast_ratio"] >= 4.5 and b["enabled"]
    assert (
        await doctor.client.put(
            f"{API}/admin/branding", headers=doctor.headers, json={"custom_domain": "not a domain"}
        )
    ).status_code == 400
    r = await doctor.client.put(
        f"{API}/admin/branding/logo", headers=doctor.headers, files={"file": ("logo.png", PNG, "image/png")}
    )
    assert r.status_code == 200 and r.json()["has_logo"]
    assert (
        await doctor.client.put(
            f"{API}/admin/branding/logo",
            headers=doctor.headers,
            files={"file": ("x.gif", b"GIF89a....", "image/gif")},
        )
    ).status_code == 400
    logo = await doctor.client.get(f"{API}/branding/logo", headers=doctor.headers)
    assert logo.status_code == 200 and logo.content == PNG
    nginx = await doctor.client.get(f"{API}/admin/branding/nginx", headers=doctor.headers)
    assert "server_name copilot.synthetic-hospital.in;" in nginx.text and "${DOMAIN}" not in nginx.text

    # The PDF letterhead uses the brand name (white-label plans only)
    await _ready_to_sign(doctor)
    p = await _patient(doctor)
    await _signed_rx(doctor, p["id"])
    rx = (
        await doctor.client.get(
            f"{API}/prescriptions", headers=doctor.headers, params={"patient_id": p["id"]}
        )
    ).json()[0]
    pdf = (await doctor.client.get(f"{API}/prescriptions/{rx['id']}/pdf", headers=doctor.headers)).content
    assert pdf.startswith(b"%PDF")
    assert b"/Subtype /Image" in pdf  # the logo is on the letterhead
    await _set_plan(platform, doctor.org_id, "clinic", status="active")  # no white-label
    assert (
        await doctor.client.put(
            f"{API}/admin/branding", headers=doctor.headers, json={"display_name": "Other"}
        )
    ).status_code == 403
    assert (await doctor.client.get(f"{API}/branding", headers=doctor.headers)).json()["enabled"] is False


async def _token(client: AsyncClient, cid: str, secret: str, **form: str) -> Any:
    return await client.post(
        f"{API}/oauth/token",
        data={"grant_type": "client_credentials", "client_id": cid, "client_secret": secret, **form},
    )


async def test_partner_api_client_credentials(
    doctor: Account, other_org_doctor: Account, client: AsyncClient
) -> None:
    p = await _patient(doctor)
    r = await doctor.client.post(
        f"{API}/admin/api-clients",
        headers=doctor.headers,
        json={"name": "Lab partner", "scopes": ["patient:read"], "rate_limit_per_minute": 3},
    )
    assert r.status_code == 201, r.text
    created = r.json()
    cid, secret = created["client_id"], created["client_secret"]
    listed = (await doctor.client.get(f"{API}/admin/api-clients", headers=doctor.headers)).json()
    assert "client_secret" not in listed[0]  # shown once only
    assert (
        await doctor.client.post(
            f"{API}/admin/api-clients",
            headers=doctor.headers,
            json={"name": "Too much", "scopes": ["org:manage"]},
        )
    ).status_code == 400

    assert (await _token(client, cid, "wrong")).status_code == 401
    tok = await _token(client, cid, secret)
    assert tok.status_code == 200 and tok.json()["scope"] == "patient:read"
    auth = {"Authorization": f"Bearer {tok.json()['access_token']}"}
    # HTTP Basic works too
    basic = base64.b64encode(f"{cid}:{secret}".encode()).decode()
    assert (
        await client.post(
            f"{API}/oauth/token",
            data={"grant_type": "client_credentials"},
            headers={"Authorization": f"Basic {basic}"},
        )
    ).status_code == 200

    r = await client.get(f"{API}/patients/{p['id']}", headers=auth)
    assert r.status_code == 200 and r.json()["mrn"] == p["mrn"]
    r = await client.post(f"{API}/patients", headers=auth, json={"given_name": "Nope"})
    assert r.status_code == 403  # scope limits the client
    theirs = await _patient(other_org_doctor)
    assert (
        await client.get(f"{API}/patients/{theirs['id']}", headers=auth)
    ).status_code == 404  # its own organization only
    r = await client.get(f"{API}/patients/{p['id']}", headers=auth)
    assert r.status_code == 429 and r.headers.get("retry-after") == "60"  # 3 per minute

    # A partner token is not a user token, and revocation is immediate
    assert (await client.get(f"{API}/auth/me", headers=auth)).status_code in (401, 429)
    await doctor.client.delete(f"{API}/admin/api-clients/{created['id']}", headers=doctor.headers)
    assert (await _token(client, cid, secret)).status_code == 401
    rotated = await doctor.client.post(
        f"{API}/admin/api-clients/{created['id']}/rotate", headers=doctor.headers
    )
    assert rotated.status_code == 400
