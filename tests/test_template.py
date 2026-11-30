"""Template schema (issue #9) and signature drift (issue #10)."""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from labcsv.readers.generic import GenericReader
from labcsv.template import (
    Signature,
    Template,
    TemplateError,
    compare_signature,
    load_template,
    save_template,
    signature_of,
    template_from_dict,
    template_to_dict,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "templates" / "ec-semicolon-ms-mV-mA.v1.json"
DEMO_A = ROOT / "examples" / "demo_a"
MICRO = chr(0xB5)


@pytest.fixture
def raw() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    return data


@pytest.fixture
def template() -> Template:
    return load_template(EXAMPLE)


def _problems(data: dict[str, Any]) -> list[str]:
    with pytest.raises(TemplateError) as exc:
        template_from_dict(data)
    return exc.value.problems


# --------------------------------------------------------------------------- loading


def test_example_template_loads(template: Template) -> None:
    assert (template.id, template.version, template.profile) == (
        "ec-semicolon-ms-mV-mA",
        1,
        "electrochemistry",
    )
    assert template.signature.header == ("t/ms", "E/mV", "I/mA")
    assert template.field("current_A") is not None
    assert template.field("current_A").unit == "mA"  # type: ignore[union-attr]


def test_round_trip(raw: dict[str, Any], template: Template) -> None:
    assert template_to_dict(template) == raw


def test_save_never_overwrites(tmp_path: Path, template: Template) -> None:
    path = save_template(template, tmp_path)
    assert path.name == "ec-semicolon-ms-mV-mA.v1.json"
    assert load_template(path) == template
    with pytest.raises(FileExistsError):
        save_template(template, tmp_path)


def test_file_name_must_match_id_and_version(tmp_path: Path) -> None:
    wrong = tmp_path / "other.json"
    wrong.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(TemplateError, match="file name"):
        load_template(wrong)


def test_invalid_json(tmp_path: Path) -> None:
    p = tmp_path / "x.v1.json"
    p.write_text("{", encoding="utf-8")
    with pytest.raises(TemplateError, match="invalid JSON"):
        load_template(p)


def test_micro_spelling_is_normalized(raw: dict[str, Any]) -> None:
    raw["signature"]["header"] = ["t/ms", "E/mV", "I/uA"]
    raw["fields"]["current_A"] = {"source": "I/uA", "unit": "uA"}
    assert template_from_dict(raw).field("current_A").unit == f"{MICRO}A"  # type: ignore[union-attr]


def test_time_is_optional(raw: dict[str, Any]) -> None:
    del raw["fields"]["time_s"]
    assert template_from_dict(raw).field("time_s") is None


# --------------------------------------------------------------------------- rejections


def _mutate(raw: dict[str, Any], path: list[str], value: Any) -> dict[str, Any]:
    data = copy.deepcopy(raw)
    target = data
    for key in path[:-1]:
        target = target[key]
    if value is _DELETE:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return data


_DELETE = object()


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (["labcsv_template"], 2, "labcsv_template must be 1"),
        (["labcsv_template"], True, "labcsv_template must be 1"),
        (["labcsv_template"], 1.0, "labcsv_template must be 1"),
        (["per_file_required"], ["reference_electrode"], "also in per_file_required"),
        (["id"], "Bad ID", "id must be"),
        (["version"], 0, "version must be"),
        (["version"], True, "version must be"),
        (["profile"], "xrd", "unknown profile"),
        (["extra"], 1, "unknown key 'extra'"),
        (["signature", "delimiter"], "|", "signature.delimiter"),
        (["signature", "decimal"], ";", "signature.decimal"),
        (["signature", "header"], [], "signature.header"),
        (["signature", "header"], ["t/ms", "t/ms", "I/mA"], "duplicate column names"),
        (["signature", "unit_row"], ["s"], "signature.unit_row"),
        (["signature", "blocks"], "two", "signature.blocks"),
        (["signature", "formula"], "x*2", "unknown key 'formula'"),
        (["fields", "current_A", "unit"], "furlong", "unknown current unit"),
        (["fields", "current_A", "unit"], "A", "names unit 'mA' but unit is 'A'"),
        (["fields", "current_A", "source"], "Im", "not in signature.header"),
        (["fields", "current_A"], _DELETE, "required field 'current_A' is missing"),
        (["fields", "charge_C"], {"source": "Q", "unit": "C"}, "not a field of profile"),
        (["fields", "time_s", "scale"], 2, "exactly 'source' and 'unit'"),
        (["fields", "potential_V", "source"], "I/mA", "mapped to more than one field"),
        (["conditions", "reference_electrode", "origin"], "file", "origin in a template"),
        (["conditions", "reference_electrode", "value"], 3, "value must be a string"),
        (["per_file_required"], ["sample_id", "sample_id"], "duplicates"),
        (["data_start"], "line 5", "data_start"),
    ],
)
def test_invalid_templates_are_rejected(
    raw: dict[str, Any], path: list[str], value: Any, message: str
) -> None:
    problems = _problems(_mutate(raw, path, value))
    assert any(message in p for p in problems), problems


def test_unit_row_must_agree_with_fields(raw: dict[str, Any]) -> None:
    raw["signature"]["header"] = ["t", "E", "I"]
    raw["signature"]["unit_row"] = ["s", "V", f"{MICRO}A"]
    raw["fields"] = {
        "time_s": {"source": "t", "unit": "s"},
        "potential_V": {"source": "E", "unit": "V"},
        "current_A": {"source": "I", "unit": "mA"},  # unit row says uA
    }
    assert any("unit row gives" in p for p in _problems(raw))


@pytest.mark.parametrize(
    "column",
    ["E/mV vs. SCE", "E/mV vs. Ag/AgCl", "E [mV vs. SCE]", "E vs. SCE [mV]", "E vs. SCE / mV"],
)
def test_header_unit_with_reference_must_agree(raw: dict[str, Any], column: str) -> None:
    """A unit followed by a reference is still checked: V here would be 1000x wrong."""
    raw["signature"]["header"] = ["t/ms", column, "I/mA"]
    raw["fields"]["potential_V"] = {"source": column, "unit": "V"}
    assert any("names unit 'mV' but unit is 'V'" in p for p in _problems(raw))
    raw["fields"]["potential_V"]["unit"] = "mV"
    assert template_from_dict(raw).field("potential_V").unit == "mV"  # type: ignore[union-attr]


def test_all_problems_are_reported_at_once(raw: dict[str, Any]) -> None:
    raw["version"] = -1
    raw["fields"]["current_A"]["unit"] = "furlong"
    assert len(_problems(raw)) >= 2


# --------------------------------------------------------------------------- drift


def _sig(template: Template, **changes: Any) -> Signature:
    return replace(template.signature, **changes)


def test_identical_signature_has_no_drift(template: Template) -> None:
    assert compare_signature(template, template.signature) == []


def test_column_order_is_not_drift(template: Template) -> None:
    assert compare_signature(template, _sig(template, header=("I/mA", "t/ms", "E/mV"))) == []


def test_undecided_decimal_in_file_is_not_drift(template: Template) -> None:
    assert compare_signature(template, _sig(template, decimal=None)) == []


def test_current_unit_change_is_drift(template: Template) -> None:
    """The plan's key case: I/mA becomes I/A, so the old factor must not apply."""
    drift = compare_signature(template, _sig(template, header=("t/ms", "E/mV", "I/A")))
    assert [(d.key, d.expected, d.found) for d in drift] == [
        ("header.missing", ["I/mA"], []),
        ("header.unexpected", [], ["I/A"]),
    ]


@pytest.mark.parametrize(
    ("changes", "key"),
    [
        ({"delimiter": ","}, "delimiter"),
        ({"decimal": "."}, "decimal"),
        ({"header": ("t/ms", "E/mV", "I/mA", "Vu")}, "header.unexpected"),
        ({"unit_row": ("s", "V", "A")}, "unit_row"),
        ({"blocks": "multiple"}, "blocks"),
    ],
)
def test_signature_changes_are_drift(template: Template, changes: dict[str, Any], key: str) -> None:
    assert [d.key for d in compare_signature(template, _sig(template, **changes))] == [key]


def test_unit_row_value_change_is_drift() -> None:
    t = template_from_dict(
        {
            "labcsv_template": 1,
            "id": "tab-unit-row",
            "version": 1,
            "profile": "electrochemistry",
            "signature": {
                "delimiter": "\t",
                "decimal": ".",
                "header": ["t", "E", "I"],
                "unit_row": ["s", "V vs. Ref.", f"{MICRO}A"],
            },
            "fields": {
                "time_s": {"source": "t", "unit": "s"},
                "potential_V": {"source": "E", "unit": "V"},
                "current_A": {"source": "I", "unit": "uA"},
            },
        }
    )
    same = _sig(t, unit_row=("s", "V vs. Ref.", "uA"))  # other micro spelling
    assert compare_signature(t, same) == []
    changed = _sig(t, unit_row=("s", "V vs. SCE", "mA"))
    assert [d.key for d in compare_signature(t, changed)] == ["unit_row.E", "unit_row.I"]
    assert "template has" in compare_signature(t, changed)[0].describe()


# --------------------------------------------------------------------------- with real files


def test_demo_a_run1_matches_example_template(template: Template) -> None:
    observed = signature_of(GenericReader().read(DEMO_A / "run1_semicolon.csv"))
    assert observed is not None
    assert compare_signature(template, observed) == []


def test_demo_a_run2_does_not_match(template: Template) -> None:
    observed = signature_of(GenericReader().read(DEMO_A / "run2_comma.csv"))
    assert observed is not None
    keys = [d.key for d in compare_signature(template, observed)]
    assert keys == ["delimiter", "decimal", "header.missing", "header.unexpected"]


def test_file_with_changed_current_unit_is_caught(tmp_path: Path, template: Template) -> None:
    p = tmp_path / "run4.csv"
    p.write_bytes(b"t/ms;E/mV;I/A\n0;100;-0,000800\n")
    observed = signature_of(GenericReader().read(p))
    assert observed is not None
    assert [d.key for d in compare_signature(template, observed)] == [
        "header.missing",
        "header.unexpected",
    ]


def test_file_without_table_has_no_signature(tmp_path: Path) -> None:
    p = tmp_path / "note.txt"
    p.write_bytes(b"nothing here\n")
    assert signature_of(GenericReader().read(p)) is None
