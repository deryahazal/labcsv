"""Field mapping, unit conversion and the file state machine.

``convert_parsed`` takes what a reader produced and a template, and decides:

1. no table                                   -> ``unsupported``
2. template signature does not fit the file   -> ``needs_review`` (drift)
3. any problem while converting               -> ``needs_review``
   (issue lines, unparseable or ambiguous cells, missing per-file values,
   file metadata that contradicts a template or user value, no data rows)
4. otherwise                                  -> ``converted``

Points are computed even for ``needs_review`` so that a report can show them,
but a standard CSV is written only for ``converted`` files.

Rules kept here, in one place:

- source order is never changed (``seq`` follows the file);
- an empty cell stays missing (``None``); it is not zero and not a problem;
- a cell whose stripped text is exactly a missing-value code declared in the
  template is missing too, and is counted by code and field;
- a non-empty cell that is not a number under the chosen decimal mark is a
  problem; nothing is guessed;
- unmapped columns are kept as raw source text in ``aux``.
"""

from __future__ import annotations

import csv
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from labcsv.lines import LineKind
from labcsv.numbers import (
    OTHER_MARK,
    DecimalMark,
    NumberParseError,
    is_number,
    may_be_reading,
    parse_number,
)
from labcsv.readers.base import Block, MetaValue, ParsedFile, RawCell
from labcsv.sniff import is_missing_token, mostly_numbers, shows_mark
from labcsv.template import (
    PROFILES,
    Drift,
    Template,
    compare_signature,
    leave_out_codes,
    select_blocks,
    signature_of,
)
from labcsv.units import InexactConversion, ValueOutOfRange, factor, split_reference, to_si


class Status(str, Enum):
    CONVERTED = "converted"
    NEEDS_REVIEW = "needs_review"
    UNSUPPORTED = "unsupported"
    ERROR = "error"


# Standard output columns of the electrochemistry profile (docs/data-contract.md).
EC_COLUMNS: tuple[str, ...] = (
    "measurement_id",
    "file_id",
    "source_line",
    "block_id",
    "seq",
    "time_s",
    "potential_V",
    "current_A",
)
AUX_PREFIX = "aux__"


@dataclass(frozen=True)
class Problem:
    """Something that keeps a file from being ``converted``."""

    reason: str
    line: int | None = None
    column: str | None = None

    def describe(self) -> str:
        where = []
        if self.line is not None:
            where.append(f"line {self.line}")
        if self.column is not None:
            where.append(f"column {self.column!r}")
        return (", ".join(where) + ": " if where else "") + self.reason


@dataclass(frozen=True)
class FieldReport:
    """How one target field was produced (for the provenance record)."""

    target: str
    source: str
    quantity: str
    unit: str
    factor: Decimal


@dataclass(frozen=True)
class ConditionValue:
    value: str
    origin: str  # "file", "template" or "user"
    line: int | None = None  # source line, for values from the file
    file_key: str | None = None  # metadata key in the file, e.g. "CONVENTION"


@dataclass(frozen=True)
class Point:
    seq: int  # 0-based order inside the block, as in the source
    source_line: int  # 1-based
    block_id: str
    values: Mapping[str, Decimal | None]  # target field -> SI value, None if missing
    aux: Mapping[str, str]  # unmapped column -> raw source text


@dataclass(frozen=True)
class ConversionResult:
    status: Status
    file_id: str
    template_id: str
    template_version: int
    decimal: DecimalMark | None  # mark used to read numbers
    decimal_origin: str | None  # "template", "file" or "user"
    fields: tuple[FieldReport, ...] = ()
    points: tuple[Point, ...] = ()
    aux_columns: tuple[str, ...] = ()
    conditions: Mapping[str, ConditionValue] = field(default_factory=dict)
    conflicts: Mapping[str, tuple[ConditionValue, ...]] = field(default_factory=dict)
    drift: tuple[Drift, ...] = ()
    problems: tuple[Problem, ...] = ()
    warnings: tuple[str, ...] = ()
    missing_cells: int = 0  # empty source cells in mapped columns
    # points the instrument marked (Gamry "Over", EC-Lab "error")
    flagged_points: int = 0
    # declared missing-value code -> target field -> cells; codes without a
    # match have an empty mapping
    missing_codes: Mapping[str, Mapping[str, int]] = field(default_factory=dict)
    # What the file itself says about its decimal mark, declared codes left out
    decimal_detected: DecimalMark | None = None
    ambiguities: tuple[str, ...] = ()

    def measurement_id(self, block_id: str) -> str:
        return f"{self.file_id}:{block_id}"


# --------------------------------------------------------------------------- decisions


def _choose_decimal(
    pf: ParsedFile, template: Template, override: DecimalMark | None
) -> tuple[DecimalMark | None, str | None]:
    if override is not None:
        return override, "user"
    if template.signature.decimal is not None:
        return template.signature.decimal, "template"
    if pf.decimal is not None:
        return pf.decimal, "file"
    return None, None


POTENTIAL_REFERENCE = "potential_reference"


def derived_conditions(block: Block, reports: tuple[FieldReport, ...]) -> dict[str, MetaValue]:
    """Conditions the file states outside its metadata.

    The reference electrode of the potential column, from a unit row such as
    ``V vs. Ref.`` or ``V vs. Ag/AgCl``, is recorded as ``potential_reference``.
    """
    out: dict[str, MetaValue] = {}
    potential = next((r for r in reports if r.target == "potential_V"), None)
    if potential is not None and block.units is not None and block.unit_line is not None:
        unit = block.units[block.column_index(potential.source)]
        reference = split_reference(unit)[1] if unit else None
        if reference:
            out[POTENTIAL_REFERENCE] = MetaValue(reference, block.unit_line)
    return out


def _resolve_values(
    pf: ParsedFile,
    template: Template,
    user_values: Mapping[str, str],
    derived: Mapping[str, MetaValue],
) -> tuple[
    dict[str, ConditionValue], dict[str, tuple[ConditionValue, ...]], list[Problem], list[str]
]:
    """Merge template conditions, file values and user values.

    A file value is looked up under the template condition's ``from_file``
    key (e.g. Gamry ``CONVENTION``), else under the condition's own name, else
    among values derived from the table (``potential_reference``).

    Precedence for the recorded value is user > file > template, but a file
    value that differs from a template or user value is a conflict: all are
    kept and the file needs review. Source information is never overwritten
    silently. A ``from_file`` key missing from the file is a warning: the
    template value is recorded but could not be checked.
    """
    resolved: dict[str, ConditionValue] = {}
    conflicts: dict[str, tuple[ConditionValue, ...]] = {}
    problems: list[Problem] = []
    warnings: list[str] = []

    names = list(template.conditions)
    names += [n for n in template.per_file_required if n not in names]
    names += [n for n in user_values if n not in names]
    names += [n for n in derived if n not in names]
    for name in names:
        condition = template.conditions.get(name)
        key = condition.from_file if condition and condition.from_file else name
        found = pf.meta.get(key) or derived.get(name)

        candidates: list[ConditionValue] = []
        if condition is not None:
            candidates.append(ConditionValue(condition.value, "template"))
        if found is not None:
            candidates.append(ConditionValue(found.value, "file", found.line, key))
        elif condition is not None and condition.from_file:
            warnings.append(
                f"{name}: {condition.from_file} not found in the file; "
                "template value recorded but not checked"
            )
        if name in user_values:
            candidates.append(ConditionValue(user_values[name], "user"))
        if not candidates:
            continue
        file_value = next((c for c in candidates if c.origin == "file"), None)
        if file_value is not None and any(c.value != file_value.value for c in candidates):
            conflicts[name] = tuple(candidates)
            others = ", ".join(f"{c.origin}={c.value!r}" for c in candidates)
            problems.append(
                Problem(f"conflicting values for {name!r}: {others}", line=file_value.line)
            )
        resolved[name] = max(candidates, key=lambda c: ("template", "file", "user").index(c.origin))

    for name in template.per_file_required:
        if name not in resolved or resolved[name].origin == "template":
            problems.append(
                Problem(f"required per-file value {name!r} is missing (use --set {name}=...)")
            )
    return resolved, conflicts, problems, warnings


# --------------------------------------------------------------------------- conversion

# "11/20/2024 11:38:41.707", "2024-11-20T11.38.41". A number never looks like this.
_DATE_AND_TIME = re.compile(
    r"[0-9]{1,4}(?P<sep>[/.-])[0-9]{1,2}(?P=sep)[0-9]{1,4}[ T][0-9]{1,2}[:.][0-9]{2}.*"
)


def _convert_block(
    block: Block,
    reports: tuple[FieldReport, ...],
    mark: DecimalMark | None,
    problems: list[Problem],
    codes: Counter[tuple[str, str]],
    declared: frozenset[str],
) -> tuple[list[Point], tuple[str, ...], int]:
    mapped = {r.source for r in reports}
    aux_columns = tuple(c for c in block.columns if c not in mapped)
    indexes = {r.target: block.column_index(r.source) for r in reports}
    aux_indexes = {c: block.column_index(c) for c in aux_columns}
    missing = 0
    points: list[Point] = []
    dates: dict[str, list[RawCell]] = {}  # time column -> cells with a date and time
    for seq, row in enumerate(block.rows):
        values: dict[str, Decimal | None] = {}
        for report in reports:
            text = row.cells[indexes[report.target]]
            stripped = text.strip()
            if not stripped:
                values[report.target] = None
                missing += 1
                continue
            if stripped in declared:  # exact text: "-999" is not "-999.0"
                values[report.target] = None
                codes[stripped, report.target] += 1
                continue
            if report.quantity == "time" and _DATE_AND_TIME.fullmatch(stripped):
                cell = RawCell(stripped, row.line, indexes[report.target])
                dates.setdefault(report.source, []).append(cell)
                values[report.target] = None
                continue
            if mark is None and ("." in text or "," in text):
                # Without a decided mark each cell would pick its own reading.
                problems.append(
                    Problem(
                        f"{stripped!r}: decimal mark not decided (use --decimal)",
                        line=row.line,
                        column=report.source,
                    )
                )
                values[report.target] = None
                continue
            try:
                number = parse_number(text, mark)
                values[report.target] = to_si(number, report.quantity, report.unit)
            except (NumberParseError, InexactConversion, ValueOutOfRange) as exc:
                problems.append(Problem(str(exc), line=row.line, column=report.source))
                values[report.target] = None
        aux = {c: row.cells[i] for c, i in aux_indexes.items()}
        points.append(Point(seq, row.line, block.id, values, aux))
    # An export option writes such text in every row: one problem is enough.
    problems += [
        Problem(
            f"{cells[0].text!r} is a date and time, not an elapsed time; {len(cells)} cell(s) "
            "of this column are not converted (export the file with elapsed time)",
            line=cells[0].line,
            column=source,
        )
        for source, cells in dates.items()
    ]
    return points, aux_columns, missing


def convert_parsed(
    pf: ParsedFile,
    template: Template,
    file_id: str,
    user_values: Mapping[str, str] | None = None,
    decimal: DecimalMark | None = None,
) -> ConversionResult:
    """Apply a template to one parsed file. Never raises for bad data."""
    user_values = user_values or {}
    if template.missing_values:
        sources = [f.source for f in template.fields]
        pf = leave_out_codes(pf, template.missing_values, sources, template.signature.tables)
    mark, mark_origin = _choose_decimal(pf, template, decimal)

    def result(status: Status, **extra: Any) -> ConversionResult:
        extra.setdefault("warnings", pf.warnings)
        return ConversionResult(
            status=status,
            file_id=file_id,
            template_id=template.id,
            template_version=template.version,
            decimal=mark,
            decimal_origin=mark_origin,
            decimal_detected=pf.decimal,
            ambiguities=pf.ambiguities,
            **extra,
        )

    tables = template.signature.tables
    selected = select_blocks(pf, tables)
    observed = signature_of(pf, tables)
    if observed is None:
        if pf.blocks:
            names = ", ".join(b.id for b in pf.blocks)
            reasons = [Problem(f"no table named {tables!r}* in this file (found: {names})")]
        else:
            reasons = [Problem(w) for w in pf.warnings] or [Problem("no data table found")]
        return result(Status.UNSUPPORTED, problems=tuple(reasons))

    drift = compare_signature(template, observed)
    if drift:
        return result(
            Status.NEEDS_REVIEW,
            drift=tuple(drift),
            problems=tuple(Problem(f"template does not fit: {d.describe()}") for d in drift),
        )

    spec = PROFILES[template.profile]
    reports = tuple(
        FieldReport(f.target, f.source, q, f.unit, factor(q, f.unit))
        for f in template.fields
        for q in (spec[f.target][0],)
    )

    # Lines the reader could not use are never dropped silently.
    problems: list[Problem] = [
        Problem(ln.reason or "unreadable line", line=ln.number)
        for ln in pf.lines
        if ln.kind is LineKind.ISSUE
    ]
    # The file left the decimal mark open and neither the template nor the
    # user decided it: the same file must not convert here and need review in
    # ``inspect``.
    if mark is None:
        problems += [Problem(f"{a} (use --decimal)") for a in pf.ambiguities]

    ids = [b.id for b in selected]
    for name in sorted({i for i in ids if ids.count(i) > 1}):
        problems.append(Problem(f"table name {name!r} occurs more than once"))

    # The template was compared with the first table only. A table that differs
    # from it may lack a mapped column or give it in another unit.
    first = selected[0]
    fitting: list[Block] = []
    for block in selected:
        if block.columns == first.columns and block.units == first.units:
            fitting.append(block)
            continue
        problems.append(
            Problem(
                f"table {block.id} has different columns or units than {first.id}; "
                f"its {len(block.rows)} row(s) are not converted",
                line=block.header_line,
            )
        )
    for block in selected:
        if block.declared_rows is not None and block.declared_rows != len(block.rows):
            problems.append(
                Problem(
                    f"table {block.id} declares {block.declared_rows} rows "
                    f"but {len(block.rows)} were read (truncated file?)",
                    line=block.header_line,
                )
            )
    warnings = list(pf.warnings)
    selected_ids = {id(b) for b in selected}
    skipped = [b.id for b in pf.blocks if id(b) not in selected_ids]
    if skipped:
        warnings.append(f"tables not converted (not selected by template): {', '.join(skipped)}")

    points: list[Point] = []
    aux_columns: tuple[str, ...] = ()
    missing = 0
    codes: Counter[tuple[str, str]] = Counter()  # (code, target field) -> cells
    declared = frozenset(template.missing_values)
    flagged = 0
    for block in fitting:
        block_points, aux_columns, block_missing = _convert_block(
            block, reports, mark, problems, codes, declared
        )
        points += block_points
        missing += block_missing
        flagged += _check_flags(pf.reader, block, problems, warnings)
    if not points:
        names = ", ".join(b.id for b in fitting)
        problems.append(Problem(f"no data rows in table {names}", line=first.header_line))

    missing_codes = {
        code: {r.target: codes[code, r.target] for r in reports if codes[code, r.target]}
        for code in template.missing_values
    }
    warnings += _numeric_code_warnings(missing_codes, reports)
    if mark is not None:
        problems += _against_mark(pf, tuple(fitting), reports, mark, declared)

    conditions, conflicts, value_problems, value_warnings = _resolve_values(
        pf, template, user_values, derived_conditions(first, reports)
    )
    problems += value_problems
    warnings += value_warnings

    return result(
        Status.NEEDS_REVIEW if problems else Status.CONVERTED,
        fields=reports,
        points=tuple(points),
        aux_columns=aux_columns,
        conditions=conditions,
        conflicts=conflicts,
        problems=tuple(problems),
        missing_cells=missing,
        missing_codes=missing_codes,
        flagged_points=flagged,
        warnings=tuple(warnings),
    )


def _numeric_code_warnings(
    missing_codes: Mapping[str, Mapping[str, int]], reports: tuple[FieldReport, ...]
) -> list[str]:
    """A code such as ``-999`` could also be a reading: say where it was used."""
    source = {r.target: r.source for r in reports}
    return [
        f"missing-value code {code!r} could also be a reading; taken as missing in "
        f"{n} cell(s) of column {source[target]!r}"
        for code, found in missing_codes.items()
        if may_be_reading(code)
        for target, n in found.items()
    ]


def _against_mark(
    pf: ParsedFile,
    selected: tuple[Block, ...],
    reports: tuple[FieldReport, ...],
    mark: DecimalMark,
    declared: frozenset[str],
) -> list[Problem]:
    """A problem if the converted values may be read with the wrong decimal mark.

    ``1.234`` read with the mark ``.`` could be 1234. When no converted value
    shows the mark clearly, a cell of the file that is written with the other
    mark must not be passed over in silence: a missing-value code (``-999,0``)
    or a number in a column that is not converted (``0,5``).
    """
    mapped = [(b, b.column_index(r.source), r.source) for b in selected for r in reports]
    example: str | None = None  # a converted value that could be read in two ways
    found: tuple[str, int, str] | None = None  # text, line and column against the mark
    for block, i, name in mapped:
        for row in block.rows:
            text = row.cells[i].strip()
            if text in declared:
                if found is None and _speaks_against(text, mark):
                    found = (text, row.line, name)
            elif mark in text and is_number(text, mark):
                if shows_mark(text):
                    return []
                example = example or text
    if example is None:  # no separator in any converted value: nothing to misread
        return []
    if found is None or pf.decimal == mark:
        found = _other_mark_elsewhere(pf, {(id(b), i) for b, i, _ in mapped}, mark)
    if found is None:
        return []
    text, line, column = found
    reason = (
        f"{text!r} points to the decimal mark {OTHER_MARK[mark]!r}, but the converted values are "
        f"read with {mark!r} and none of them shows that mark clearly (e.g. {example!r})"
    )
    return [Problem(reason, line=line, column=column)]


def _speaks_against(text: str, mark: DecimalMark) -> bool:
    """The text can be a number under the other mark but is none under ``mark``."""
    return (
        ("." in text or "," in text)
        and may_be_reading(text, OTHER_MARK[mark])
        and not is_number(text, mark)
    )


def _other_mark_elsewhere(
    pf: ParsedFile, mapped: set[tuple[int, int]], mark: DecimalMark
) -> tuple[str, int, str] | None:
    """The first cell that clearly uses the other mark in a column not converted.

    Only numeric columns count, in every table of the file. ``0,5`` is clear
    against ``.``; ``1,234`` is not, because its comma may separate thousands.
    """
    for block in pf.blocks:
        for i, name in enumerate(block.columns):
            if (id(block), i) in mapped:
                continue
            column = [(t, r.line) for r in block.rows if (t := r.cells[i].strip())]
            numbers = [(t, line) for t, line in column if may_be_reading(t)]
            clear = (
                (t, line, name)
                for t, line in numbers
                if _speaks_against(t, mark) and (shows_mark(t) or not may_be_reading(t, mark))
            )
            first = next(clear, None)
            if first is None:
                continue
            missing = sum(is_missing_token(t) for t, _ in column)
            if mostly_numbers(len(numbers), missing, len(column)):
                return first
    return None


@dataclass(frozen=True)
class FlagColumn:
    """A column in which an instrument marks the condition of each point."""

    column: str
    clean: str  # a clean point holds only this character
    review: bool  # True: each flagged point is a problem; False: one warning


# By reader. A flag is reported as it is, not interpreted.
# - Gamry documents "Over" as "a code indicating various kinds of error
#   conditions"; the meaning of each character is not documented.
# - The EC-Lab manual names "error" an error bit and says nothing more. It is
#   often set in ordinary files, mostly on the first row after a potential step.
FLAG_COLUMNS: dict[str, FlagColumn] = {
    "gamry_dta": FlagColumn("Over", ".", review=True),
    "biologic_mpt": FlagColumn("error", "0", review=False),
}
_MAX_FLAG_LINES = 5


def _check_flags(reader: str, block: Block, problems: list[Problem], warnings: list[str]) -> int:
    """Report the rows whose flag column is not clean; return how many."""
    spec = FLAG_COLUMNS.get(reader)
    if spec is None or spec.column not in block.columns:
        return 0
    index = block.column_index(spec.column)
    flagged: list[RawCell] = []
    for row in block.rows:
        text = row.cells[index].strip()
        if text and set(text) != {spec.clean}:
            flagged.append(RawCell(text, row.line, index))
    if spec.review:
        problems += [
            Problem(
                f"instrument flag {cell.text!r}: the instrument reported an error "
                "condition for this point",
                line=cell.line,
                column=spec.column,
            )
            for cell in flagged
        ]
    elif flagged:
        shown = ", ".join(str(cell.line) for cell in flagged[:_MAX_FLAG_LINES])
        lines = "line" if len(flagged) == 1 else "lines"
        more = ", ..." if len(flagged) > _MAX_FLAG_LINES else ""
        warnings.append(
            f"column {spec.column!r} is not {spec.clean!r} in {len(flagged)} row(s) "
            f"({lines} {shown}{more}); the manufacturer does not document what this "
            "means, so check these points"
        )
    return len(flagged)


# --------------------------------------------------------------------------- output


def _format(value: Decimal | None) -> str:
    return "" if value is None else str(value)


def output_columns(result: ConversionResult) -> list[str]:
    return list(EC_COLUMNS) + [AUX_PREFIX + c for c in result.aux_columns]


def iter_rows(result: ConversionResult) -> Iterable[list[str]]:
    for p in result.points:
        yield [
            result.measurement_id(p.block_id),
            result.file_id,
            str(p.source_line),
            p.block_id,
            str(p.seq),
            _format(p.values.get("time_s")),
            _format(p.values.get("potential_V")),
            _format(p.values.get("current_A")),
            *(p.aux[c] for c in result.aux_columns),
        ]


def write_standard_csv(result: ConversionResult, path: Path) -> None:
    """Write the standard CSV (UTF-8, ``,``, ``.``, LF). Only for converted files."""
    if result.status is not Status.CONVERTED:
        raise ValueError(f"refusing to write a standard CSV for a {result.status.value} file")
    with path.open("x", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(output_columns(result))
        writer.writerows(iter_rows(result))
