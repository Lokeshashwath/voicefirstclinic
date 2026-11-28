"""Load the global medicine catalogue.

    uv run python -m app.modules.medicines.seed --dev-sample

Uses the owner database role (global rows are not writable by the app role) and upserts, so it is safe to
re-run. Only the development sample exists today; it is refused when APP_ENV=production. A licensed
source (ADR-0014) gets its own loader.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import get_settings
from app.modules.medicines.models import Medicine, build_search_text

DEV_SAMPLE = Path(__file__).with_name("data") / "dev_sample.json"


def dev_sample_rows() -> list[dict[str, Any]]:
    data = json.loads(DEV_SAMPLE.read_text(encoding="utf-8"))
    source, version = data["source"], data["source_version"]
    rows: list[dict[str, Any]] = []
    by_generic: dict[str, dict[str, Any]] = {}

    def row(generic: str, brand: str | None, strength: str | None, form: str, route: str,
            drug_class: str | None, synonyms: list[str]) -> dict[str, Any]:  # fmt: skip
        return {
            "organization_id": None,
            "generic_name": generic,
            "brand_name": brand,
            "strength": strength,
            "dosage_form": form,
            "route": route,
            "drug_class": drug_class,
            "synonyms": synonyms,
            "is_active": True,
            "source": source,
            "source_version": version,
            "search_text": build_search_text(generic, brand, synonyms),
        }

    for m in data["medicines"]:
        by_generic.setdefault(m["generic"], m)
        for strength in m["strengths"]:
            rows.append(
                row(
                    m["generic"], None, strength, m["form"], m["route"], m.get("class"), m.get("synonyms", [])
                )
            )
    for b in data["brands"]:
        base = by_generic.get(b["generic"], {})
        rows.append(
            row(
                b["generic"],
                b["brand"],
                b["strength"],
                b["form"],
                b.get("route") or base.get("route", "oral"),
                b.get("class") or base.get("class"),
                base.get("synonyms", []),
            )
        )
    return rows


async def load_rows(engine: AsyncEngine, rows: list[dict[str, Any]]) -> int:
    stmt = insert(Medicine).values(rows)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_medicine_catalogue_product",
        set_={
            "route": stmt.excluded.route,
            "drug_class": stmt.excluded.drug_class,
            "synonyms": stmt.excluded.synonyms,
            "is_active": stmt.excluded.is_active,
            "source": stmt.excluded.source,
            "source_version": stmt.excluded.source_version,
            "search_text": stmt.excluded.search_text,
        },
    )
    async with engine.begin() as conn:
        await conn.execute(stmt)
    return len(rows)


async def seed_dev_sample(owner_url: str | None = None) -> int:
    settings = get_settings()
    if settings.is_production:
        raise SystemExit("Refusing to load the unverified development sample into a production database.")
    engine = create_async_engine(owner_url or settings.database_owner_url)
    try:
        return await load_rows(engine, dev_sample_rows())
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--dev-sample", action="store_true", help="load the unverified development sample")
    args = parser.parse_args()
    if not args.dev_sample:
        parser.error("choose a source: --dev-sample (a licensed loader arrives with ADR-0014)")
    count = asyncio.run(seed_dev_sample())
    print(f"Loaded {count} catalogue rows (dev_sample, unverified).")


if __name__ == "__main__":
    main()
