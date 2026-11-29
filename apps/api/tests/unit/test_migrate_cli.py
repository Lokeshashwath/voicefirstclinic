"""Phase 6.7: the deploy-time migrate command tolerates a rollback to older code."""

from __future__ import annotations

from alembic.config import Config
from alembic.script import ScriptDirectory

from app.cli.migrate import ALEMBIC_INI, is_known


def _script() -> ScriptDirectory:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_INI.parent / "migrations"))
    return ScriptDirectory.from_config(cfg)


def test_known_revisions_upgrade() -> None:
    script = _script()
    head = script.get_current_head()
    assert is_known(script, None)  # empty database: upgrade
    assert is_known(script, head)  # current: upgrade is a no-op
    first = next(r for r in script.walk_revisions() if r.down_revision is None)
    assert is_known(script, first.revision)  # older database: upgrade


def test_revision_from_a_newer_release_is_skipped() -> None:
    assert not is_known(_script(), "20991231_9999_from_a_newer_release")
