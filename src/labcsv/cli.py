"""Command line interface: labcsv inspect | make-template | check | convert.

Exit codes: 0 everything clear; 1 something needs review (inspect: an
ambiguity, issue line, warning or no table; make-template, check and convert:
a file that is not converted); 2 error.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from labcsv import __version__
from labcsv.batch import OutputNotEmpty, collect_sources, convert_path
from labcsv.convert import Status, convert_parsed
from labcsv.lines import LineKind
from labcsv.provenance import file_id
from labcsv.readers import read_file
from labcsv.readers.base import ParsedFile
from labcsv.sniff import DELIMITER_NAMES
from labcsv.template import (
    TemplateError,
    load_template,
    parse_template_filename,
    save_template,
    template_from_file,
)

EXIT_OK = 0
EXIT_REVIEW = 1
EXIT_ERROR = 2

_PREVIEW_ROWS = 5
_MAX_LISTED = 10


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="labcsv", description=__doc__)
    p.add_argument("--version", action="version", version=f"labcsv {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("inspect", help="show the detected format of one file")
    sp.add_argument("file")

    sp = sub.add_parser("make-template", help="create a template from one file")
    sp.add_argument("file")
    sp.add_argument(
        "--map",
        action="append",
        default=[],
        metavar="TARGET=COLUMN",
        help="e.g. current_A='I/mA' (Gamry files default to T, Vf, Im; "
        "EC-Lab files to time/s, Ewe/V and I/mA or <I>/mA)",
    )
    sp.add_argument(
        "--unit",
        action="append",
        default=[],
        metavar="TARGET=UNIT",
        help="unit when neither the unit row nor the column name gives one",
    )
    sp.add_argument("--tables", help="table name to convert, e.g. CURVE (Gamry)")
    sp.add_argument(
        "--pin",
        action="append",
        default=[],
        metavar="KEY",
        help="metadata key whose value must stay the same in later files "
        "(pinned by default: TAG, CONVENTION and IRCOMP for Gamry, Technique for EC-Lab)",
    )
    sp.add_argument(
        "--missing",
        action="append",
        default=[],
        metavar="CODE",
        help="exact cell text that stands for a missing value in the mapped columns, "
        "e.g. --missing=NaN --missing=-999 (write the = before a code that starts with '-')",
    )
    sp.add_argument("--decimal", choices=[".", ","], help="decimal mark if the file cannot tell")
    sp.add_argument("--out", required=True, help="template path, named <id>.v<version>.json")

    sp = sub.add_parser(
        "check", help="dry run: show what convert would decide, without writing anything"
    )
    sp.add_argument("path", help="file or folder")
    sp.add_argument("--template", required=True)
    sp.add_argument("--decimal", choices=[".", ","])
    sp.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")

    sp = sub.add_parser("convert", help="convert a file or folder with a template")
    sp.add_argument("path")
    sp.add_argument("--template", required=True)
    sp.add_argument("--out", required=True, help="new or empty output folder")
    sp.add_argument("--decimal", choices=[".", ","])
    sp.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    sp.add_argument(
        "--redact", action="store_true", help="mask operator, paths, serials and similar"
    )
    return p


def _pairs(items: Sequence[str], option: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key.strip() or not value.strip():
            raise ValueError(f"{option} expects KEY=VALUE, got {item!r}")
        if key.strip() in out:
            raise ValueError(f"{option} {key.strip()!r} given twice")
        out[key.strip()] = value.strip()
    return out


def _describe_delimiter(d: str) -> str:
    return f"{DELIMITER_NAMES.get(d, repr(d))} ({d!r})" if d else "not detected"


def print_inspection(pf: ParsedFile, out: TextIO) -> bool:
    """Print a human-readable report. Returns True if anything needs review."""
    w = out.write
    counts = pf.counts()
    bom = "with BOM" if pf.has_bom else "no BOM"
    w(f"file:        {pf.path}\n")
    w(f"encoding:    {pf.encoding} ({bom}), line endings {pf.line_ending}\n")
    w(f"delimiter:   {_describe_delimiter(pf.delimiter)}\n")
    w(f"decimal:     {pf.decimal!r}\n" if pf.decimal else "decimal:     not decided\n")

    w(f"reader:      {pf.reader}\n")
    incomplete = []
    for block in pf.blocks:
        if len(pf.blocks) > 1 or block.id != "0":
            w(f"table:       {block.id}\n")
        header = "none" if block.header_line is None else f"line {block.header_line}"
        w(f"header:      {header}  {list(block.columns)}\n")
        if block.units is not None:
            w(f"unit row:    line {block.unit_line}  {list(block.units)}\n")
        if block.rows:
            first, last = block.rows[0].line, block.rows[-1].line
            w(f"data:        lines {first}-{last}, {len(block.rows)} rows, ")
            w(f"{len(block.columns)} columns\n")
        if block.declared_rows is not None:
            w(f"declared:    {block.declared_rows} rows\n")
            if block.declared_rows != len(block.rows):
                incomplete.append(
                    f"table {block.id} declares {block.declared_rows} rows "
                    f"but {len(block.rows)} were read"
                )
        if not block.rows:
            incomplete.append(f"table {block.id} has no data rows")
    if pf.meta:
        items = list(pf.meta.items())
        w(f"metadata ({len(items)}):\n")
        for key, mv in items[:_MAX_LISTED]:
            w(f"  line {mv.line:>4}  {key} = {mv.value}\n")
        if len(items) > _MAX_LISTED:
            w(f"  ... {len(items) - _MAX_LISTED} more\n")

    w(
        f"lines:       total {counts.total} = header {counts.header} + meta {counts.meta}"
        f" + blank {counts.blank} + data {counts.data} + issue {counts.issue}\n"
    )

    data_lines = [ln for ln in pf.lines if ln.kind is LineKind.DATA][:_PREVIEW_ROWS]
    if data_lines:
        w("first data lines:\n")
        width = len(str(data_lines[-1].number))
        for ln in data_lines:
            w(f"  {ln.number:>{width}} | {ln.raw}\n")

    issues = [ln for ln in pf.lines if ln.kind is LineKind.ISSUE]
    if issues:
        w(f"issues ({len(issues)}):\n")
        for ln in issues[:_MAX_LISTED]:
            w(f"  line {ln.number}: {ln.reason} | {ln.raw}\n")
        if len(issues) > _MAX_LISTED:
            w(f"  ... {len(issues) - _MAX_LISTED} more\n")
    sections = (
        ("ambiguities", pf.ambiguities),
        ("warnings", (*pf.warnings, *incomplete)),
    )
    for title, messages in sections:
        if messages:
            w(f"{title}:\n")
            for message in messages:
                w(f"  - {message}\n")

    needs_review = bool(issues or pf.ambiguities or pf.warnings or incomplete or not pf.blocks)
    w("status:      " + ("needs review" if needs_review else "ok") + "\n")
    return needs_review


def _inspect(path: Path, out: TextIO) -> int:
    try:
        pf = read_file(path)
    except OSError as exc:
        print(f"labcsv inspect: cannot read {path}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_REVIEW if print_inspection(pf, out) else EXIT_OK


def _error(command: str, message: str) -> int:
    print(f"labcsv {command}: {message}", file=sys.stderr)
    return EXIT_ERROR


def _convert(args: argparse.Namespace, out: TextIO) -> int:
    source, out_dir = Path(args.path), Path(args.out)
    if not source.exists():
        return _error("convert", f"{source} does not exist")
    try:
        template = load_template(Path(args.template))
        user_values = _pairs(args.set, "--set")
    except (TemplateError, ValueError, OSError) as exc:
        return _error("convert", str(exc))
    try:
        report = convert_path(
            source,
            template,
            out_dir,
            user_values=user_values,
            decimal=args.decimal,
            redact=args.redact,
        )
    except OutputNotEmpty as exc:
        return _error("convert", str(exc))
    except OSError as exc:  # e.g. --out below a file, or a full disk
        return _error("convert", f"cannot write to {out_dir}: {exc}")

    width = max((len(s.value) for s in Status), default=0)
    for o in report.outcomes:
        noted = f", {o.warnings} warning{'s' if o.warnings > 1 else ''}" if o.warnings else ""
        detail = f"-> {o.output.as_posix()} ({o.points} points{noted})" if o.output else ""
        if o.problems:
            more = f" (+{len(o.problems) - 1} more)" if len(o.problems) > 1 else ""
            detail = f"{o.problems[0]}{more}"
        out.write(f"{o.status.value:<{width}}  {o.source.as_posix()}  {detail}\n")
    counts = ", ".join(f"{report.count(s)} {s.value}" for s in Status if report.count(s))
    out.write(f"\n{len(report.outcomes)} file(s): {counts or 'none found'}\n")
    out.write(f"output: {out_dir} (see summary.csv and *.provenance.json)\n")
    if any(o.output and o.warnings for o in report.outcomes):
        out.write('warnings: listed under "warnings" in the *.provenance.json files\n')

    if report.count(Status.ERROR):
        return EXIT_ERROR
    if len(report.outcomes) != report.count(Status.CONVERTED) or not report.outcomes:
        return EXIT_REVIEW
    return EXIT_OK


def _make_template(args: argparse.Namespace, out: TextIO) -> int:
    path, target = Path(args.file), Path(args.out)
    try:
        template_id, version = parse_template_filename(target.name)
        mapping = _pairs(args.map, "--map")
        units = _pairs(args.unit, "--unit")
        pf = read_file(path)
        template = template_from_file(
            pf,
            template_id=template_id,
            version=version,
            mapping=mapping,
            units=units,
            tables=args.tables,
            decimal=args.decimal,
            pins=args.pin,
            missing_values=args.missing,
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        saved = save_template(template, target.parent)
    except TemplateError as exc:
        print("labcsv make-template: template not saved:", file=sys.stderr)
        for problem in exc.problems:
            print(f"  - {problem}", file=sys.stderr)
        return EXIT_ERROR
    except FileExistsError:
        return _error("make-template", f"{target} exists; save a new version instead")
    except (ValueError, OSError) as exc:
        return _error("make-template", str(exc))

    out.write(f"saved {saved}\n")
    for f in template.fields:
        out.write(f"  {f.target:<12} <- {f.source!r} [{f.unit}]\n")
    for name, c in template.conditions.items():
        if c.from_file:
            out.write(f"  pinned {name} = {c.value!r} (file key {c.from_file})\n")
    check = convert_parsed(pf, template, file_id="check")
    for code, cells in check.missing_codes.items():
        out.write(f"  missing value {code!r}: {sum(cells.values())} cell(s) in this file\n")
    out.write(f"check on {path.name}: {check.status.value}\n")
    for found in check.problems[:_MAX_LISTED]:
        out.write(f"  - {found.describe()}\n")
    return EXIT_OK if check.status is Status.CONVERTED else EXIT_REVIEW


def _check(args: argparse.Namespace, out: TextIO) -> int:
    """Apply the template to every file and report; nothing is written."""
    source = Path(args.path)
    if not source.exists():
        return _error("check", f"{source} does not exist")
    try:
        template = load_template(Path(args.template))
        user_values = _pairs(args.set, "--set")
    except (TemplateError, ValueError, OSError) as exc:
        return _error("check", str(exc))

    root, files = collect_sources(source)
    width = max(len(s.value) for s in Status)
    counts = {s: 0 for s in Status}
    for path in files:
        name = path.relative_to(root).as_posix()
        try:
            r = convert_parsed(
                read_file(path),
                template,
                file_id=file_id(path),
                user_values=user_values,
                decimal=args.decimal,
            )
        except Exception as exc:  # one file must never stop the check
            counts[Status.ERROR] += 1
            out.write(f"{Status.ERROR.value:<{width}}  {name}\n  - {type(exc).__name__}: {exc}\n")
            continue
        counts[r.status] += 1
        detail = ""
        if r.status is Status.CONVERTED:
            origin = f" from {r.decimal_origin}" if r.decimal_origin else ""
            mark = f", decimal {r.decimal!r}{origin}" if r.decimal else ""
            detail = f"  ({len(r.points)} points{mark})"
        out.write(f"{r.status.value:<{width}}  {name}{detail}\n")
        for problem in r.problems[:_MAX_LISTED]:
            out.write(f"  - {problem.describe()}\n")
        if len(r.problems) > _MAX_LISTED:
            out.write(f"  - ... {len(r.problems) - _MAX_LISTED} more problems\n")
        reasons = {p.reason for p in r.problems}
        for warning in r.warnings:
            if warning not in reasons:
                out.write(f"  warning: {warning}\n")

    summary = ", ".join(f"{n} {s.value}" for s, n in counts.items() if n)
    out.write(f"\n{len(files)} file(s): {summary or 'none found'}\nnothing was written\n")
    if counts[Status.ERROR]:
        return EXIT_ERROR
    return EXIT_OK if files and counts[Status.CONVERTED] == len(files) else EXIT_REVIEW


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        # Instrument files often contain characters (e.g. the micro sign) that a
        # legacy Windows console code page cannot print.
        sys.stdout.reconfigure(errors="backslashreplace")
    if args.command == "inspect":
        return _inspect(Path(args.file), sys.stdout)
    if args.command == "convert":
        return _convert(args, sys.stdout)
    if args.command == "check":
        return _check(args, sys.stdout)
    return _make_template(args, sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
