"""White-label branding (Phase 6.5): display name, a primary colour with accessible contrast, a logo for
the web app and the PDF letterhead, and an optional custom domain (served through the Nginx template)."""

from __future__ import annotations

import base64
import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.modules.organizations.models import Organization
from app.storage.objects import get_decrypted

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
MIN_CONTRAST = 4.5  # WCAG 2.2 AA for normal text, against white


def _luminance(hex_color: str) -> float:
    def channel(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex_color[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_with_white(hex_color: str) -> float:
    return round((1.05) / (_luminance(hex_color) + 0.05), 2)


def check_color(value: str) -> str:
    if not HEX.match(value):
        raise AppError("Use a colour like #1D4ED8.")
    ratio = contrast_with_white(value)
    if ratio < MIN_CONTRAST:
        raise AppError(
            f"This colour is too light for text on white (contrast {ratio}:1; at least {MIN_CONTRAST}:1 "
            "is needed for accessibility). Choose a darker shade."
        )
    return value.upper()


def check_domain(value: str) -> str:
    v = value.strip().lower().rstrip(".")
    if not DOMAIN.match(v):
        raise AppError("Enter a domain name like copilot.example-hospital.in.")
    return v


@dataclass(frozen=True)
class Letterhead:
    display_name: str
    color: tuple[int, int, int] | None
    logo: bytes | None


def branding_of(org: Organization) -> dict[str, Any]:
    return dict((org.settings or {}).get("branding") or {})


async def letterhead(session: AsyncSession, org_id: uuid.UUID) -> Letterhead | None:
    """Only for plans that include white-label; otherwise PDFs use the standard letterhead."""
    from app.modules.billing.service import can

    org = await session.get(Organization, org_id)
    if org is None:
        return None
    b = branding_of(org)
    if not b or not await can(session, org_id, "white_label"):
        return None
    logo = None
    if b.get("logo_key") and b.get("logo_wrapped_key"):
        logo = await get_decrypted(b["logo_key"], base64.b64decode(b["logo_wrapped_key"]))
    color = b.get("primary_color")
    rgb = tuple(int(color[i : i + 2], 16) for i in (1, 3, 5)) if color else None
    return Letterhead(display_name=b.get("display_name") or org.name, color=rgb, logo=logo)  # type: ignore[arg-type]
