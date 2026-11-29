"""Apply migrations at deploy time, and stay out of the way during a rollback (docs/runbooks/rollback.md).

    python -m app.cli.migrate

``alembic upgrade head`` fails when the database is at a revision this code does not know, which is exactly
the state after rolling back to an older release whose successor added a migration. Migrations are additive by
policy, so older code runs on the newer schema: in that case this prints the revision and exits 0 without
touching the database. Every other case (empty database, known revision) runs ``alembic upgrade head``.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def is_known(script: ScriptDirectory, revision: str | None) -> bool:
    """True if this code's migration history contains ``revision`` (None: nothing applied yet)."""
    if revision is None:
        return True
    try:
        return script.get_revision(revision) is not None
    except CommandError:
        return False


async def _current_revisions() -> list[str]:
    engine = create_async_engine(get_settings().database_owner_url)
    try:
        async with engine.connect() as conn:
            rows = (await conn.execute(text("SELECT version_num FROM alembic_version"))).all()
            return [str(r[0]) for r in rows]
    except ProgrammingError:  # no alembic_version table: a new database
        return []
    finally:
        await engine.dispose()


def main() -> int:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_INI.parent / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    current = asyncio.run(_current_revisions())
    unknown = [r for r in current if not is_known(script, r)]
    if unknown:
        print(
            f"database is at revision {', '.join(unknown)}, newer than this release "
            f"(head {script.get_current_head()}): skipping upgrade (rollback; migrations are additive)"
        )
        return 0
    command.upgrade(cfg, "head")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
