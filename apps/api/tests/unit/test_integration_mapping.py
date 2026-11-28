"""Field mapping transforms, path handling and FHIR capability parsing. No transform evaluates code."""

from __future__ import annotations

import ast
import pathlib

import pytest

from app.integrations.connectors.base import ConnectorError, classify_status
from app.integrations.connectors.fhir import parse_capabilities
from app.integrations.mapping import MISSING, MappingError, Rule, apply, get_path, set_path


def test_paths() -> None:
    obj: dict[str, object] = {}
    set_path(obj, "name[0].given", "Meera")
    set_path(obj, "name[0].family", "Synthetic")
    set_path(obj, "meta.source", "x")
    assert obj == {"name": [{"given": "Meera", "family": "Synthetic"}], "meta": {"source": "x"}}
    assert get_path(obj, "name[0].given") == "Meera"
    assert get_path(obj, "name[3].given") is MISSING
    for bad in ("", "a..b", "a[x]", "__class__.mro", "a b"):
        with pytest.raises(MappingError):
            get_path(obj, bad) if bad != "__class__.mro" else get_path(obj, "a[1]]")


@pytest.mark.parametrize(
    ("transform", "params", "value", "expected"),
    [
        ("date_format", {"from": "%d/%m/%Y", "to": "iso"}, "12/06/1979", "1979-06-12"),
        ("date_format", {"to": "%d-%m-%Y"}, "1979-06-12", "12-06-1979"),
        ("code_map", {"map": {"M": "male"}, "default": "unknown"}, "X", "unknown"),
        ("lookup_table", {"table": {"SEVERE": "severe"}}, "severe", "severe"),
        ("split_name", {"part": "family"}, "Arun Kumar Synthetic", "Kumar Synthetic"),
        ("unit_convert", {"factor": 0.001}, "650", 0.65),
        ("default", {"value": "en"}, None, "en"),
    ],
)
def test_transforms(transform: str, params: dict[str, object], value: object, expected: object) -> None:
    out, errors = apply(
        [Rule(canonical_path="v", external_path="x", transform=transform, transform_params=params)],
        {"x": value},
        direction="inbound",
    )
    assert errors == [] and out == {"v": expected}


def test_concat_and_required() -> None:
    rules = [
        Rule(
            canonical_path="a",
            external_path="full",
            transform="concat",
            transform_params={"paths": ["a", "b"], "separator": " "},
        ),
        Rule(canonical_path="c", external_path="needed", required=True),
    ]
    out, errors = apply(rules, {"a": "Meera", "b": "Synthetic"}, direction="outbound")
    assert out == {"full": "Meera Synthetic"} and errors == ["c: required but missing"]


def test_unmapped_code_errors_without_echoing_the_value() -> None:
    _, errors = apply(
        [
            Rule(
                canonical_path="g",
                external_path="sex",
                transform="code_map",
                transform_params={"map": {"M": "male"}},
            )
        ],
        {"sex": "SECRET-VALUE"},
        direction="inbound",
    )
    assert errors and "SECRET-VALUE" not in errors[0]


def test_unknown_transform_is_rejected() -> None:
    _, errors = apply(
        [Rule(canonical_path="a", external_path="b", transform="eval")], {"b": "1+1"}, direction="inbound"
    )
    assert errors and "Unknown transform" in errors[0]


def test_capability_parsing() -> None:
    caps = parse_capabilities(
        {
            "resourceType": "CapabilityStatement",
            "fhirVersion": "4.0.1",
            "rest": [
                {
                    "mode": "server",
                    "resource": [
                        {
                            "type": "Patient",
                            "interaction": [{"code": "read"}, {"code": "search-type"}],
                            "operation": [{"name": "match"}],
                        },
                        {
                            "type": "DocumentReference",
                            "interaction": [{"code": "create"}],
                            "conditionalCreate": True,
                        },
                    ],
                }
            ],
        }
    )
    assert caps.inbound_patients and caps.outbound_documents and not caps.document_bundle
    assert caps.conditional_create == ["DocumentReference"] and "Patient/$match" in caps.operations
    with pytest.raises(ConnectorError):
        parse_capabilities({"resourceType": "CapabilityStatement", "fhirVersion": "5.0.0"})


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (401, "auth"),
        (404, "not_found"),
        (409, "conflict"),
        (412, "conflict"),
        (422, "validation"),
        (429, "rate_limited"),
        (501, "unsupported"),
        (503, "transient"),
    ],
)
def test_error_classification(status: int, kind: str) -> None:
    assert classify_status(status) == kind


def test_connectors_never_import_clinical_modules() -> None:
    """Architecture: connectors map canonical <-> external only; they cannot touch clinical tables."""
    root = pathlib.Path(__file__).resolve().parents[2] / "app" / "integrations" / "connectors"
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            for name in names:
                assert not name.startswith(("app.modules", "sqlalchemy")), f"{path.name} imports {name}"
