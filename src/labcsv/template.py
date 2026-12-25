"""Template schema, validation and signature comparison. Issues #9 and #10.

Templates are data only: no expressions, no code, no new units. Loading is
strict: unknown keys, unknown units and a template that contradicts itself
(e.g. column ``I/mA`` declared with unit ``A``) are rejected with every
problem listed. See docs/template-format.md.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from labcsv.numbers import DecimalMark
from labcsv.readers.base import Block, ParsedFile
from labcsv.sniff import DECIMAL_AMBIGUITY, decide_decimal, numeric_cells
from labcsv.units import UNITS, is_known, normalize_unit, split_reference, unit_from_header

TEMPLATE_FORMAT_VERSION = 1

# profile -> target field -> (quantity, required)
PROFILES: dict[str, dict[str, tuple[str, bool]]] = {
    "electrochemistry": {
        "time_s": ("time", False),
        "potential_V": ("potential", True),
        "current_A": ("current", True),
    },
}

DELIMITERS = (",", ";", "\t")
BLOCK_PATTERNS = ("single", "multiple")
# Case matters in unit names (mV vs MV), so ids may use upper case too.
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_TOP_KEYS = {
    "labcsv_template",
    "id",
    "version",
    "profile",
    "signature",
    "data_start",
    "fields",
    "conditions",
    "per_file_required",
    "missing_values",
}
_OPTIONAL_KEYS = {"conditions", "per_file_required", "data_start", "missing_values"}
_SIGNATURE_KEYS = {"delimiter", "decimal", "header", "unit_row", "blocks", "tables"}
# "0", "0.0", "-0,00", "0E+0": zero under any decimal mark.
_ZERO = re.compile(
    r"[+\-\u2212]?(?:0+(?:[.,]0*)?|[.,]0+)(?:[eE][+\-\u2212]?[0-9]+)?",
)
_TABLE_NAME = re.compile(r"[A-Za-z][A-Za-z_]*")


class TemplateError(ValueError):
    """The template is invalid. ``problems`` lists every reason."""

    def __init__(self, problems: list[str], source: str = "template") -> None:
        super().__init__(f"{source}: " + "; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Signature:
    """What a file must look like for the template to apply."""

    delimiter: str
    decimal: DecimalMark | None
    header: tuple[str, ...]
    unit_row: tuple[str | None, ...] | None
    blocks: str = "single"
    # Name of the tables to convert in files with several named tables (Gamry
    # DTA): "CURVE" selects CURVE, CURVE1, CURVE2, ... but not OCVCURVE.
    # None selects every table.
    tables: str | None = None

    def units_by_column(self) -> dict[str, str | None] | None:
        if self.unit_row is None:
            return None
        return dict(zip(self.header, self.unit_row, strict=True))


@dataclass(frozen=True)
class FieldMap:
    target: str  # e.g. "current_A"
    source: str  # column name in the export, e.g. "I/mA"
    unit: str  # source unit, canonical spelling, e.g. "mA"


@dataclass(frozen=True)
class Condition:
    value: str
    origin: str = "template"
    # Metadata key in the file that must hold the same value, e.g. "CONVENTION"
    # in a Gamry DTA file. A different value makes the file needs_review.
    from_file: str | None = None


@dataclass(frozen=True)
class Template:
    id: str
    version: int
    profile: str
    signature: Signature
    fields: tuple[FieldMap, ...]
    conditions: Mapping[str, Condition]
    per_file_required: tuple[str, ...]
    data_start: str = "after_header"
    # Exact cell texts that stand for "no value" in the mapped columns.
    missing_values: tuple[str, ...] = ()

    @property
    def filename(self) -> str:
        return f"{self.id}.v{self.version}.json"

    def field(self, target: str) -> FieldMap | None:
        return next((f for f in self.fields if f.target == target), None)


@dataclass(frozen=True)
class Drift:
    """One difference between a template signature and a file."""

    key: str
    expected: Any
    found: Any

    def describe(self) -> str:
        if self.key == "header.missing":
            return f"columns missing from the file: {self.expected!r}"
        if self.key == "header.unexpected":
            return f"columns not in the template: {self.found!r}"
        return f"{self.key}: template has {self.expected!r}, file has {self.found!r}"


# --------------------------------------------------------------------------- parsing


def _check_keys(obj: Mapping[str, Any], allowed: set[str], where: str, out: list[str]) -> None:
    for key in sorted(set(obj) - allowed):
        out.append(f"{where}: unknown key {key!r}")


def template_from_dict(data: Any, source: str = "template") -> Template:
    """Validate a parsed JSON object and build a :class:`Template`."""
    p: list[str] = []
    if not isinstance(data, dict):
        raise TemplateError(["top level must be a JSON object"], source)
    _check_keys(data, _TOP_KEYS, "template", p)
    for key in sorted(_TOP_KEYS - _OPTIONAL_KEYS - set(data)):
        p.append(f"missing key {key!r}")
    if p:
        raise TemplateError(p, source)

    marker = data["labcsv_template"]
    # type() and not isinstance(): true and 1.0 are not the format version 1
    if type(marker) is not int or marker != TEMPLATE_FORMAT_VERSION:
        p.append(f"labcsv_template must be {TEMPLATE_FORMAT_VERSION}")
    tid = data["id"]
    if not (isinstance(tid, str) and _ID.fullmatch(tid)):
        p.append("id must be 1-64 letters, digits, '-' or '_', starting with a letter or digit")
    version = data["version"]
    if not (isinstance(version, int) and not isinstance(version, bool) and version >= 1):
        p.append("version must be an integer >= 1")
    profile = data["profile"]
    if profile not in PROFILES:
        p.append(f"unknown profile {profile!r} (known: {', '.join(PROFILES)})")
    if data.get("data_start", "after_header") != "after_header":
        p.append("data_start must be 'after_header'")

    signature = _parse_signature(data["signature"], p)
    fields = _parse_fields(data["fields"], profile, signature, p)
    conditions = _parse_conditions(data.get("conditions", {}), p)
    per_file = data.get("per_file_required", [])
    if not (isinstance(per_file, list) and all(isinstance(x, str) and x for x in per_file)):
        p.append("per_file_required must be a list of non-empty strings")
        per_file = []
    elif len(set(per_file)) != len(per_file):
        p.append("per_file_required has duplicates")
    for name in sorted(set(per_file) & set(conditions)):
        p.append(
            f"conditions.{name}: also in per_file_required; a template value "
            "cannot stand in for a value each file must supply"
        )
    missing_values = _parse_missing_values(data.get("missing_values", []), p)

    if p or signature is None:
        raise TemplateError(p or ["invalid signature"], source)
    return Template(
        id=tid,
        version=version,
        profile=profile,
        signature=signature,
        fields=fields,
        conditions=conditions,
        per_file_required=tuple(per_file),
        missing_values=missing_values,
    )


def _parse_signature(sig: Any, p: list[str]) -> Signature | None:
    if not isinstance(sig, dict):
        p.append("signature must be an object")
        return None
    _check_keys(sig, _SIGNATURE_KEYS, "signature", p)
    for key in sorted({"delimiter", "header"} - set(sig)):
        p.append(f"signature: missing key {key!r}")
    delimiter = sig.get("delimiter")
    if delimiter not in DELIMITERS:
        p.append(f"signature.delimiter must be one of {list(DELIMITERS)}")
    decimal = sig.get("decimal")
    if decimal not in (".", ",", None):
        p.append("signature.decimal must be '.', ',' or null")
    header = sig.get("header")
    if not (isinstance(header, list) and header and all(isinstance(h, str) for h in header)):
        p.append("signature.header must be a non-empty list of strings")
        return None
    if len(set(header)) != len(header):
        p.append("signature.header has duplicate column names")
    unit_row = sig.get("unit_row")
    if unit_row is not None:
        if not (
            isinstance(unit_row, list)
            and len(unit_row) == len(header)
            and all(u is None or isinstance(u, str) for u in unit_row)
        ):
            p.append("signature.unit_row must be null or a list of strings/null, one per column")
            unit_row = None
    blocks = sig.get("blocks", "single")
    if blocks not in BLOCK_PATTERNS:
        p.append(f"signature.blocks must be one of {list(BLOCK_PATTERNS)}")
    tables = sig.get("tables")
    if tables is not None and not (isinstance(tables, str) and _TABLE_NAME.fullmatch(tables)):
        p.append("signature.tables must be null or a table name such as 'CURVE'")
        tables = None
    return Signature(
        delimiter=delimiter if isinstance(delimiter, str) else "",
        decimal=decimal if decimal in (".", ",") else None,
        header=tuple(header),
        unit_row=None if unit_row is None else tuple(unit_row),
        blocks=blocks if isinstance(blocks, str) else "single",
        tables=tables,
    )


def _parse_fields(
    fields: Any, profile: Any, signature: Signature | None, p: list[str]
) -> tuple[FieldMap, ...]:
    if not isinstance(fields, dict) or not fields:
        p.append("fields must be a non-empty object")
        return ()
    spec = PROFILES.get(profile) if isinstance(profile, str) else None
    out: list[FieldMap] = []
    for target, entry in fields.items():
        where = f"fields.{target}"
        if spec is not None and target not in spec:
            p.append(f"{where}: not a field of profile {profile!r} (known: {', '.join(spec)})")
            continue
        if not isinstance(entry, dict) or set(entry) != {"source", "unit"}:
            p.append(f"{where}: must be an object with exactly 'source' and 'unit'")
            continue
        source, unit = entry["source"], entry["unit"]
        if not (isinstance(source, str) and source and isinstance(unit, str) and unit):
            p.append(f"{where}: 'source' and 'unit' must be non-empty strings")
            continue
        unit = normalize_unit(unit)
        if spec is not None:
            quantity = spec[target][0]
            if not is_known(quantity, unit):
                p.append(
                    f"{where}: unknown {quantity} unit {unit!r} "
                    f"(known: {', '.join(UNITS[quantity])})"
                )
        if signature is not None:
            _check_against_signature(where, source, unit, signature, p)
        out.append(FieldMap(target, source, unit))

    if spec is not None:
        for target, (_, required) in spec.items():
            if required and target not in fields:
                p.append(f"fields: required field {target!r} is missing")
    sources = [f.source for f in out]
    for s in sorted({s for s in sources if sources.count(s) > 1}):
        p.append(f"fields: column {s!r} is mapped to more than one field")
    return tuple(out)


def _check_against_signature(
    where: str, source: str, unit: str, signature: Signature, p: list[str]
) -> None:
    """A template must not contradict itself about a column's unit."""
    if source not in signature.header:
        p.append(f"{where}: source column {source!r} is not in signature.header")
        return
    in_header = unit_from_header(source)
    if in_header is not None and _known_anywhere(in_header) and in_header != unit:
        p.append(f"{where}: column {source!r} names unit {in_header!r} but unit is {unit!r}")
    row = signature.units_by_column()
    if row is not None and row.get(source) is not None:
        row_unit = normalize_unit(split_reference(row[source] or "")[0])
        if row_unit != unit:
            p.append(f"{where}: unit row gives {row[source]!r} for {source!r} but unit is {unit!r}")


def _known_anywhere(unit: str) -> bool:
    return any(unit in table for table in UNITS.values())


def _parse_conditions(conditions: Any, p: list[str]) -> dict[str, Condition]:
    if not isinstance(conditions, dict):
        p.append("conditions must be an object")
        return {}
    out: dict[str, Condition] = {}
    for name, entry in conditions.items():
        where = f"conditions.{name}"
        if not isinstance(entry, dict) or not set(entry) <= {"value", "origin", "from_file"}:
            p.append(f"{where}: must be an object with 'value' and optional 'origin', 'from_file'")
            continue
        value, origin = entry.get("value"), entry.get("origin", "template")
        from_file = entry.get("from_file")
        if not isinstance(value, str):
            p.append(f"{where}: value must be a string")
            continue
        if origin != "template":
            p.append(f"{where}: origin in a template must be 'template'")
            continue
        if from_file is not None and not (isinstance(from_file, str) and from_file.strip()):
            p.append(f"{where}: from_file must be a metadata key")
            continue
        out[name] = Condition(value, origin, from_file)
    return out


def _parse_missing_values(codes: Any, p: list[str]) -> tuple[str, ...]:
    """Codes are compared with the stripped cell text, so each must be such a text.

    Zero is refused: it is an ordinary reading (the first time point, no
    current), so as a code it would remove real values from every file.
    """
    if not (isinstance(codes, list) and all(isinstance(c, str) for c in codes)):
        p.append("missing_values must be a list of strings")
        return ()
    for code in dict.fromkeys(codes):
        where = f"missing_values: code {code!r}"
        if not code.strip():
            p.append(f"{where} is empty; an empty cell is always missing")
        elif code != code.strip():
            p.append(f"{where} has surrounding whitespace; cells are compared without it")
        elif _ZERO.fullmatch(code):
            p.append(f"{where} is zero, which is an ordinary reading")
        if codes.count(code) > 1:
            p.append(f"{where} is listed more than once")
    return tuple(codes)


def _condition_to_dict(c: Condition) -> dict[str, str]:
    data = {"value": c.value, "origin": c.origin}
    if c.from_file is not None:
        data["from_file"] = c.from_file
    return data


# --------------------------------------------------------------------------- files


def load_template(path: Path) -> Template:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise TemplateError([f"invalid JSON: {exc}"], str(path)) from None
    template = template_from_dict(data, str(path))
    if path.name != template.filename:
        raise TemplateError(
            [f"file name must be {template.filename!r} (id and version)"], str(path)
        )
    return template


def template_to_dict(t: Template) -> dict[str, Any]:
    signature: dict[str, Any] = {
        "delimiter": t.signature.delimiter,
        "decimal": t.signature.decimal,
        "header": list(t.signature.header),
        "unit_row": None if t.signature.unit_row is None else list(t.signature.unit_row),
        "blocks": t.signature.blocks,
    }
    if t.signature.tables is not None:
        signature["tables"] = t.signature.tables
    data: dict[str, Any] = {
        "labcsv_template": TEMPLATE_FORMAT_VERSION,
        "id": t.id,
        "version": t.version,
        "profile": t.profile,
        "signature": signature,
        "data_start": t.data_start,
        "fields": {f.target: {"source": f.source, "unit": f.unit} for f in t.fields},
        "conditions": {k: _condition_to_dict(c) for k, c in t.conditions.items()},
        "per_file_required": list(t.per_file_required),
    }
    if t.missing_values:  # older versions reject the key, so it is written only when used
        data["missing_values"] = list(t.missing_values)
    return data


def save_template(t: Template, folder: Path) -> Path:
    """Write ``<id>.v<version>.json``; never overwrite an existing version."""
    path = folder / t.filename
    text = json.dumps(template_to_dict(t), indent=2, ensure_ascii=False) + "\n"
    with path.open("x", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


# --------------------------------------------------------------------------- drift


def select_blocks(pf: ParsedFile, tables: str | None) -> tuple[Block, ...]:
    """Blocks named ``tables`` or ``tables`` + digits; all blocks if ``tables`` is None."""
    if tables is None:
        return pf.blocks
    pattern = re.compile(re.escape(tables) + r"\d*")
    return tuple(b for b in pf.blocks if pattern.fullmatch(b.id))


def leave_out_codes(
    pf: ParsedFile, codes: Collection[str], columns: Collection[str], tables: str | None
) -> ParsedFile:
    """Decide the decimal mark again without the declared missing-value codes.

    A reader does not know the codes and counts ``-999,0`` as a number. A code
    says nothing about how the file writes its values, so it must neither
    decide nor contradict the mark. Codes count only in ``columns`` of the
    selected tables. A file without any of them is returned as it is.
    """
    known = frozenset(codes)
    mapped = {  # by identity: two tables may have the same name
        id(b): [i for i, name in enumerate(b.columns) if name in columns]
        for b in select_blocks(pf, tables)
    }

    def is_code(cells: Sequence[str], i: int) -> bool:
        return i < len(cells) and cells[i].strip() in known

    if not any(
        is_code(r.cells, i) for b in pf.blocks for i in mapped.get(id(b), ()) for r in b.rows
    ):
        return pf
    numbers: list[str] = []
    for block in pf.blocks:
        rows = [list(r.cells) for r in block.rows]
        for i in mapped.get(id(block), ()):
            for row in rows:
                if is_code(row, i):
                    row[i] = ""
        numbers += numeric_cells(rows)
    decimal, undecided = decide_decimal(numbers)
    others = [a for a in pf.ambiguities if not a.startswith(DECIMAL_AMBIGUITY)]
    return replace(pf, decimal=decimal, ambiguities=(*others, *undecided))


def signature_of(pf: ParsedFile, tables: str | None = None) -> Signature | None:
    """The signature a parsed file presents; ``None`` if it has no selected table.

    Header and units come from the first selected block; ``labcsv.convert``
    checks that the other selected blocks agree with it.
    """
    blocks = select_blocks(pf, tables)
    if not blocks:
        return None
    first = blocks[0]
    return Signature(
        delimiter=pf.delimiter,
        decimal=pf.decimal,
        header=first.columns,
        unit_row=first.units,
        blocks="single" if len(blocks) == 1 else "multiple",
        tables=tables,
    )


def compare_signature(template: Template, observed: Signature) -> list[Drift]:
    """Every difference that makes the template unsafe for this file.

    Column order alone is not drift. A file whose decimal mark could not be
    decided is not drift either: deciding it is the template's job.
    """
    expected = template.signature
    drift: list[Drift] = []
    if observed.delimiter != expected.delimiter:
        drift.append(Drift("delimiter", expected.delimiter, observed.delimiter))
    if (
        expected.decimal is not None
        and observed.decimal is not None
        and observed.decimal != expected.decimal
    ):
        drift.append(Drift("decimal", expected.decimal, observed.decimal))

    exp_cols, obs_cols = set(expected.header), set(observed.header)
    missing = [c for c in expected.header if c not in obs_cols]
    extra = [c for c in observed.header if c not in exp_cols]
    if missing:
        drift.append(Drift("header.missing", missing, []))
    if extra:
        drift.append(Drift("header.unexpected", [], extra))

    exp_units, obs_units = expected.units_by_column(), observed.units_by_column()
    if (exp_units is None) != (obs_units is None):
        drift.append(
            Drift(
                "unit_row",
                "present" if exp_units else "absent",
                "present" if obs_units else "absent",
            )
        )
    elif exp_units is not None and obs_units is not None:
        for col in expected.header:
            if col in obs_units and _unit_key(exp_units[col]) != _unit_key(obs_units[col]):
                drift.append(Drift(f"unit_row.{col}", exp_units[col], obs_units[col]))

    if observed.blocks != expected.blocks:
        drift.append(Drift("blocks", expected.blocks, observed.blocks))
    return drift


def _unit_key(unit: str | None) -> str | None:
    return None if unit is None else normalize_unit(unit)


# --------------------------------------------------------------------------- creation

# Column names that Gamry Framework uses for the measured quantities.
GAMRY_DEFAULT_MAP = {"time_s": "T", "potential_V": "Vf", "current_A": "Im"}
# Gamry setup parameters that change how Vf and Im must be read. make-template
# pins them (raw codes, not translated) so that a later file recorded with a
# different setting is sent to review. condition name -> metadata key
GAMRY_PINNED = {
    "experiment_type": "TAG",
    "gamry_current_convention": "CONVENTION",
    "gamry_ir_compensation": "IRCOMP",
}
# Column names that EC-Lab uses for the measured quantities. The current is
# either instantaneous (I) or averaged (<I>), depending on the technique and its
# settings. control/V is the potential that was set, not measured.
BIOLOGIC_DEFAULT_MAP = {"time_s": "time/s", "potential_V": "Ewe/V"}
BIOLOGIC_CURRENTS = ("I/mA", "<I>/mA")
BIOLOGIC_PINNED = {"technique": "Technique"}
# Readers whose files have default columns and setup keys to pin.
_PINNED = {"gamry_dta": GAMRY_PINNED, "biologic_mpt": BIOLOGIC_PINNED}
_FILENAME = re.compile(r"(?P<id>.+)\.v(?P<version>[0-9]+)\.json")


def parse_template_filename(name: str) -> tuple[str, int]:
    """``ec-x.v1.json`` -> ``("ec-x", 1)``."""
    m = _FILENAME.fullmatch(name)
    if m is None:
        raise TemplateError([f"template file name must look like <id>.v<version>.json: {name!r}"])
    return m["id"], int(m["version"])


def _default_map(reader: str, first: Block) -> dict[str, str]:
    """The measured columns of an instrument format, if the table has them all."""
    if reader == "gamry_dta":
        wanted = GAMRY_DEFAULT_MAP
    elif reader == "biologic_mpt":
        currents = [c for c in BIOLOGIC_CURRENTS if c in first.columns]
        if len(currents) > 1:
            fixed = " ".join(f'--map "{t}={c}"' for t, c in BIOLOGIC_DEFAULT_MAP.items())
            options = " or ".join(f'--map "current_A={c}"' for c in currents)
            raise TemplateError(
                [
                    f"table {first.id} has both {' and '.join(currents)} (instantaneous and "
                    f"averaged current); choose one: {fixed} and {options}"
                ]
            )
        current = currents[0] if currents else " or ".join(BIOLOGIC_CURRENTS)
        wanted = {**BIOLOGIC_DEFAULT_MAP, "current_A": current}
    else:
        raise TemplateError(["map the columns with --map TARGET=COLUMN"])
    absent = [f"{c} ({t})" for t, c in wanted.items() if c not in first.columns]
    if absent:
        raise TemplateError(
            [
                f"table {first.id} has no column {', '.join(absent)}; "
                "choose another table with --tables or map the columns with --map"
            ]
        )
    return dict(wanted)


def template_from_file(
    pf: ParsedFile,
    *,
    template_id: str,
    version: int,
    mapping: Mapping[str, str] | None = None,
    units: Mapping[str, str] | None = None,
    tables: str | None = None,
    decimal: DecimalMark | None = None,
    pins: Sequence[str] = (),
    missing_values: Sequence[str] = (),
    profile: str = "electrochemistry",
) -> Template:
    """Build a template from a first file and the user's column choices.

    The unit of each mapped column comes from ``units`` if given, else from the
    file's unit row, else from the column name (``I/mA``). If none of these
    gives a unit, the template is rejected and the problem names the field.
    The result is validated exactly like a template loaded from disk.

    Metadata keys in ``pins`` (plus the setup keys in ``GAMRY_PINNED`` or
    ``BIOLOGIC_PINNED`` for files of these instruments) become conditions with
    ``from_file``: their value in this file is stored, and a later file with a
    different value needs review.

    ``missing_values`` are the texts that stand for "no value" in the mapped
    columns; they are left out when the decimal mark is decided.
    """
    blocks = select_blocks(pf, tables)
    if not blocks:
        raise TemplateError([f"no table to build a template from (tables={tables!r})"])
    first = blocks[0]
    if len({b.columns for b in blocks}) > 1:
        names = ", ".join(b.id for b in blocks)
        raise TemplateError(
            [
                f"the tables {names} do not all have the same columns; "
                "choose the tables to convert with --tables NAME (e.g. --tables CURVE)"
            ]
        )
    if mapping is None or not mapping:
        mapping = _default_map(pf.reader, first)
    units = units or {}
    row = dict(zip(first.columns, first.units, strict=True)) if first.units else {}

    problems: list[str] = []
    fields: dict[str, dict[str, str]] = {}
    for target, column in mapping.items():
        unit = units.get(target)
        if column not in first.columns:
            problems.append(f"--map {target}: no column {column!r} in table {first.id}")
            continue
        if unit is None and row.get(column):
            unit = split_reference(row[column] or "")[0]
        if unit is None:
            unit = unit_from_header(column)
        if unit is None:
            problems.append(
                f"{target}: unit of column {column!r} unknown; use --unit {target}=UNIT"
            )
            continue
        fields[target] = {"source": column, "unit": unit}
    for target in units:
        if target not in mapping:
            problems.append(f"--unit {target}: field is not mapped")
    pinned = {n: k for n, k in _PINNED.get(pf.reader, {}).items() if k in pf.meta}
    for key in pins:
        if key not in pf.meta:
            problems.append(f"--pin {key}: no such metadata key in this file")
        elif key not in pinned.values():
            pinned[key] = key
    if problems:
        raise TemplateError(problems)
    conditions = {
        name: {"value": pf.meta[key].value, "origin": "template", "from_file": key}
        for name, key in pinned.items()
    }

    pf = leave_out_codes(pf, missing_values, mapping.values(), tables)
    data: dict[str, Any] = {
        "labcsv_template": TEMPLATE_FORMAT_VERSION,
        "id": template_id,
        "version": version,
        "profile": profile,
        "signature": {
            "delimiter": pf.delimiter,
            "decimal": decimal if decimal is not None else pf.decimal,
            "header": list(first.columns),
            "unit_row": None if first.units is None else list(first.units),
            "blocks": "single" if len(blocks) == 1 else "multiple",
            **({"tables": tables} if tables is not None else {}),
        },
        "fields": fields,
        "conditions": conditions,
        "per_file_required": [],
        # A single string would otherwise become one code per character.
        "missing_values": missing_values
        if isinstance(missing_values, str)
        else list(missing_values),
    }
    return template_from_dict(data, f"{template_id}.v{version}.json")
