"""Field mapping engine (INTEGRATION_GUIDE.md section 5).

Paths are dotted with optional list indexes (``name[0].given``). Transforms come from a fixed library;
nothing in a mapping is ever evaluated as code.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel

_SEGMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_\-]*)(?:\[(\d{1,3})\])?$")
MISSING: Any = object()


class MappingError(ValueError):
    pass


class Rule(BaseModel):
    canonical_path: str
    external_path: str
    transform: str | None = None
    transform_params: dict[str, Any] = {}
    required: bool = False


def _segments(path: str) -> list[tuple[str, int | None]]:
    if not path or len(path) > 200:
        raise MappingError(f"Invalid path {path!r}")
    out: list[tuple[str, int | None]] = []
    for part in path.split("."):
        m = _SEGMENT.match(part)
        if not m:
            raise MappingError(f"Invalid path segment {part!r}")
        out.append((m.group(1), int(m.group(2)) if m.group(2) is not None else None))
    return out


def get_path(obj: Any, path: str) -> Any:
    cur = obj
    for key, index in _segments(path):
        if not isinstance(cur, dict) or key not in cur:
            return MISSING
        cur = cur[key]
        if index is not None:
            if not isinstance(cur, list) or index >= len(cur):
                return MISSING
            cur = cur[index]
    return cur


def set_path(obj: dict[str, Any], path: str, value: Any) -> None:
    segs = _segments(path)
    cur: Any = obj
    for n, (key, index) in enumerate(segs):
        last = n == len(segs) - 1
        if index is None:
            if last:
                cur[key] = value
                return
            cur = cur.setdefault(key, {})
            if not isinstance(cur, dict):
                raise MappingError(f"Path {path!r} conflicts with an earlier mapping")
        else:
            lst = cur.setdefault(key, [])
            if not isinstance(lst, list):
                raise MappingError(f"Path {path!r} conflicts with an earlier mapping")
            while len(lst) <= index:
                lst.append({} if not last else None)
            if last:
                lst[index] = value
                return
            if not isinstance(lst[index], dict):
                lst[index] = {}
            cur = lst[index]


# --- transforms ------------------------------------------------------------------------------------

Transform = Callable[[Any, dict[str, Any], dict[str, Any]], Any]


def _date_format(value: Any, params: dict[str, Any], _src: dict[str, Any]) -> Any:
    if value is MISSING or value is None:
        return value
    src_fmt, dst_fmt = params.get("from", "iso"), params.get("to", "iso")
    if isinstance(value, datetime | date):
        parsed: datetime | date = value
    elif src_fmt == "iso":
        try:
            parsed = (
                datetime.fromisoformat(str(value)) if "T" in str(value) else date.fromisoformat(str(value))
            )
        except ValueError:
            raise MappingError("date_format: the value is not an ISO date") from None
    else:
        try:
            parsed = datetime.strptime(str(value), str(src_fmt))
        except ValueError:
            raise MappingError(f"date_format: the value does not match {src_fmt}") from None
        if "%H" not in str(src_fmt):
            parsed = parsed.date()
    return parsed.isoformat() if dst_fmt == "iso" else parsed.strftime(str(dst_fmt))


def _code_map(value: Any, params: dict[str, Any], _src: dict[str, Any]) -> Any:
    if value is MISSING or value is None:
        return value
    table = params.get("map")
    if not isinstance(table, dict):
        raise MappingError("code_map needs a 'map' object")
    if str(value) in table:
        return table[str(value)]
    if "default" in params:
        return params["default"]
    raise MappingError("code_map: a code has no mapping")  # the value itself is not echoed (may be PHI)


def _lookup_table(value: Any, params: dict[str, Any], src: dict[str, Any]) -> Any:
    table = params.get("table")
    if not isinstance(table, dict):
        raise MappingError("lookup_table needs a 'table' object")
    lowered = {str(k).lower(): v for k, v in table.items()}
    return _code_map(
        str(value).lower() if value not in (MISSING, None) else value,
        {"map": lowered, **({"default": params["default"]} if "default" in params else {})},
        src,
    )


def _concat(value: Any, params: dict[str, Any], src: dict[str, Any]) -> Any:
    paths = params.get("paths")
    if not isinstance(paths, list) or not paths:
        raise MappingError("concat needs a 'paths' list")
    parts = [get_path(src, str(p)) for p in paths]
    joined = str(params.get("separator", " ")).join(str(p) for p in parts if p not in (MISSING, None, ""))
    return joined or MISSING


def _split_name(value: Any, params: dict[str, Any], _src: dict[str, Any]) -> Any:
    if value is MISSING or value is None:
        return value
    words = str(value).split()
    part = params.get("part", "given")
    if not words:
        return MISSING
    if part == "given":
        return words[0]
    if part == "family":
        return " ".join(words[1:]) or MISSING
    raise MappingError("split_name: part must be 'given' or 'family'")


def _unit_convert(value: Any, params: dict[str, Any], _src: dict[str, Any]) -> Any:
    if value is MISSING or value is None:
        return value
    try:
        factor = float(params.get("factor", 1))
        offset = float(params.get("offset", 0))
        return round(float(value) * factor + offset, 6)
    except (TypeError, ValueError):
        raise MappingError("unit_convert: the value is not a number") from None


def _default(value: Any, params: dict[str, Any], _src: dict[str, Any]) -> Any:
    if value is MISSING or value is None or value == "":
        if "value" not in params:
            raise MappingError("default needs a 'value'")
        return params["value"]
    return value


TRANSFORMS: dict[str, Transform] = {
    "date_format": _date_format,
    "code_map": _code_map,
    "lookup_table": _lookup_table,
    "concat": _concat,
    "split_name": _split_name,
    "unit_convert": _unit_convert,
    "default": _default,
}


def validate_rule(rule: Rule) -> None:
    _segments(rule.canonical_path)
    _segments(rule.external_path)
    if rule.transform is not None and rule.transform not in TRANSFORMS:
        raise MappingError(f"Unknown transform {rule.transform!r}. Allowed: {', '.join(sorted(TRANSFORMS))}")


def apply(rules: list[Rule], source: dict[str, Any], *, direction: str) -> tuple[dict[str, Any], list[str]]:
    """Map ``source`` with ``rules``. Outbound reads canonical paths; inbound reads external paths.

    Returns (output, errors). Error messages name paths and transforms, never values.
    """
    out: dict[str, Any] = {}
    errors: list[str] = []
    for rule in rules:
        read, write = (
            (rule.canonical_path, rule.external_path)
            if direction == "outbound"
            else (rule.external_path, rule.canonical_path)
        )
        try:
            validate_rule(rule)
            value = get_path(source, read)
            if rule.transform:
                value = TRANSFORMS[rule.transform](value, rule.transform_params, source)
            if value is MISSING or value is None:
                if rule.required:
                    errors.append(f"{read}: required but missing")
                continue
            set_path(out, write, value)
        except MappingError as exc:
            errors.append(f"{read}: {exc}")
    return out, errors
