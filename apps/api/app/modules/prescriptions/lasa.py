"""Look-alike / sound-alike (LASA) medicine names.

Starter list of well-known confusable generic pairs (from the ISMP/FDA tall-man lettering lists). It needs
review by a pharmacist before production and should grow with local experience. A dictated name in this
list always raises a clarification, even when it matched the catalogue exactly.
"""

from __future__ import annotations

LASA_PAIRS: tuple[tuple[str, str], ...] = (
    ("hydralazine", "hydroxyzine"),
    ("clonidine", "clonazepam"),
    ("tramadol", "trazodone"),
    ("prednisone", "prednisolone"),
    ("glipizide", "glyburide"),
    ("carbamazepine", "oxcarbazepine"),
    ("risperidone", "ropinirole"),
    ("lamotrigine", "lamivudine"),
)

_INDEX: dict[str, set[str]] = {}
for a, b in LASA_PAIRS:
    _INDEX.setdefault(a, set()).add(b)
    _INDEX.setdefault(b, set()).add(a)


def sound_alikes(name: str | None) -> list[str]:
    if not name:
        return []
    return sorted(_INDEX.get(name.strip().lower(), set()))
