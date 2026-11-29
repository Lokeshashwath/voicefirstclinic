"""Phase 6.7: the re-encryption CLI moves stored data to the new master key and stays readable.

The CLI walks the whole test database, so the test rotates back to the original key in ``finally``:
later tests must still read everything under key id 1.
"""

from __future__ import annotations

import base64
import os

import pytest
from sqlalchemy import text

from app.cli import rotate_encryption_key as cli
from app.core import crypto
from app.core.config import get_settings
from tests.conftest import Account, synthetic_patient


def _use(monkeypatch: pytest.MonkeyPatch, key: str, kid: int, previous: str) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "encryption_master_key", key)
    monkeypatch.setattr(s, "encryption_key_id", kid)
    monkeypatch.setattr(s, "encryption_previous_keys", previous)
    crypto._keys.cache_clear()


async def test_rotation_reencrypts_and_data_stays_readable(
    doctor: Account, owner_conn: object, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    s = get_settings()
    old_key, old_id = s.encryption_master_key, s.encryption_key_id
    new_key, new_id = base64.b64encode(os.urandom(32)).decode(), old_id + 1
    r = await doctor.client.post("/api/v1/patients", headers=doctor.headers, json=synthetic_patient())
    assert r.status_code == 201, r.text
    pid = r.json()["id"]

    async def stored_key_id() -> int:
        blob = (
            await owner_conn.execute(  # type: ignore[attr-defined]
                text("SELECT phone_enc FROM patients WHERE id = :i"), {"i": pid}
            )
        ).scalar_one()
        return crypto.key_id_of(bytes(blob))

    assert await stored_key_id() == old_id
    try:
        _use(monkeypatch, new_key, new_id, f"{old_id}:{old_key}")
        await cli.main(dry_run=True)
        assert "would re-encrypt: 0" not in capsys.readouterr().out
        assert await stored_key_id() == old_id  # dry run changes nothing

        await cli.main(dry_run=False)
        assert await stored_key_id() == new_id
        await cli.main(dry_run=True)
        assert "would re-encrypt: 0" in capsys.readouterr().out  # nothing left under the old key

        _use(monkeypatch, new_key, new_id, "")  # old key retired: the data must still read
        got = await doctor.client.get(f"/api/v1/patients/{pid}", headers=doctor.headers)
        assert got.status_code == 200 and got.json()["phone"]
    finally:
        _use(monkeypatch, old_key, old_id, f"{new_id}:{new_key}")
        await cli.main(dry_run=False)  # back to key 1 for the rest of the suite
        monkeypatch.undo()
        crypto._keys.cache_clear()
    assert await stored_key_id() == old_id
