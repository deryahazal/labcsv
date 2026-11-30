"""Folder conversion with a staging area and a summary CSV. Issue #14.

- the output folder must be new or empty: earlier results are never overwritten;
- one bad file never stops the others (an unexpected exception becomes an
  ``error`` record for that file);
- sources are only read; nothing next to them is changed;
- outputs keep the source's relative folder; two sources that would map to
  the same output name both keep their full file name instead;
- each output is written to ``.staging/`` first and moved into place only
  after it has been written completely.

Output per source ``a/run1.DTA``:
    a/run1.csv               standard CSV (only for ``converted`` files)
    a/run1.provenance.json   provenance record (always)
and one ``summary.csv`` for the whole run.
"""

from __future__ import annotations

import csv
import os
import shutil
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from labcsv.convert import Status, convert_parsed, write_standard_csv
from labcsv.numbers import DecimalMark
from labcsv.provenance import build_record, dumps, error_record, sha256_file
from labcsv.readers import read_file
from labcsv.template import Template

STAGING = ".staging"
SUMMARY = "summary.csv"
SUMMARY_COLUMNS = (
    "source",
    "status",
    "reader",
    "template",
    "points",
    "problems",
    "first_problem",
    "output",
    "provenance",
)


class OutputNotEmpty(Exception):
    """The output folder already contains files."""


@dataclass(frozen=True)
class FileOutcome:
    source: Path  # relative to the input root
    status: Status
    reader: str | None
    points: int
    problems: tuple[str, ...]
    output: Path | None  # relative to the output folder
    provenance: Path  # relative to the output folder


@dataclass(frozen=True)
class BatchReport:
    outcomes: tuple[FileOutcome, ...]

    def count(self, status: Status) -> int:
        return sum(o.status is status for o in self.outcomes)


def collect_sources(path: Path, out_dir: Path | None = None) -> tuple[Path, list[Path]]:
    """Return ``(root, files)``; hidden files and the output folder are skipped."""
    if path.is_file():
        return path.parent, [path]
    out_resolved = out_dir.resolve() if out_dir is not None else None
    files = []
    for p in sorted(path.rglob("*")):
        rel = p.relative_to(path)
        if any(part.startswith(".") for part in rel.parts) or not p.is_file():
            continue
        if out_resolved is not None and (
            out_resolved == p.resolve() or out_resolved in p.resolve().parents
        ):
            continue
        files.append(p)
    return path, files


def plan_outputs(relatives: list[Path]) -> dict[Path, Path]:
    """Map each relative source to an output stem without collisions."""
    stems = {r: r.with_suffix("") for r in relatives}
    clashes = Counter(str(s).casefold() for s in stems.values())
    reserved = Path(SUMMARY).stem.casefold()  # "summary.csv" belongs to the run

    def keeps_full_name(stem: Path) -> bool:
        return clashes[str(stem).casefold()] > 1 or str(stem).casefold() == reserved

    return {r: (r if keeps_full_name(s) else s) for r, s in stems.items()}


def _prepare_out_dir(out_dir: Path) -> None:
    if out_dir.exists():
        if not out_dir.is_dir():
            raise OutputNotEmpty(f"{out_dir} exists and is not a folder")
        if any(out_dir.iterdir()):
            raise OutputNotEmpty(f"{out_dir} is not empty; choose a new output folder")
    out_dir.mkdir(parents=True, exist_ok=True)


def _publish(staged: Path, final: Path) -> None:
    final.parent.mkdir(parents=True, exist_ok=True)
    if final.exists():
        raise FileExistsError(final)
    os.replace(staged, final)


def convert_path(
    path: Path,
    template: Template,
    out_dir: Path,
    *,
    user_values: Mapping[str, str] | None = None,
    decimal: DecimalMark | None = None,
    redact: bool = False,
    clock: Callable[[], str] | None = None,
) -> BatchReport:
    """Convert one file or every file under a folder."""
    root, sources = collect_sources(path, out_dir)
    _prepare_out_dir(out_dir)
    staging = out_dir / STAGING
    staging.mkdir()
    stems = plan_outputs([s.relative_to(root) for s in sources])
    outcomes: list[FileOutcome] = []

    try:
        for source in sources:
            rel = source.relative_to(root)
            stem = stems[rel]
            outcomes.append(
                _convert_one(
                    source,
                    rel,
                    stem,
                    template,
                    out_dir,
                    staging,
                    user_values or {},
                    decimal,
                    redact,
                    clock,
                )
            )
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    report = BatchReport(tuple(outcomes))
    _write_summary(report, out_dir / SUMMARY, template)
    return report


def _convert_one(
    source: Path,
    rel: Path,
    stem: Path,
    template: Template,
    out_dir: Path,
    staging: Path,
    user_values: Mapping[str, str],
    decimal: DecimalMark | None,
    redact: bool,
    clock: Callable[[], str] | None,
) -> FileOutcome:
    csv_rel = stem.parent / (stem.name + ".csv")
    json_rel = stem.parent / (stem.name + ".provenance.json")
    staged_csv = staging / csv_rel
    staged_json = staging / json_rel
    staged_csv.parent.mkdir(parents=True, exist_ok=True)
    created = clock() if clock else None

    source_sha: str | None = None
    try:
        source_sha = sha256_file(source)
        pf = read_file(source)
        result = convert_parsed(
            pf, template, file_id=source_sha[:12], user_values=user_values, decimal=decimal
        )
        output_rel: Path | None = None
        output_sha: str | None = None
        if result.status is Status.CONVERTED:
            write_standard_csv(result, staged_csv)
            output_rel, output_sha = csv_rel, sha256_file(staged_csv)
        record = build_record(
            pf=pf,
            template=template,
            result=result,
            source_relative=rel,
            source_sha256=source_sha,
            output_relative=output_rel,
            output_sha256=output_sha,
            redact=redact,
            created_utc=created,
        )
        staged_json.write_text(dumps(record), encoding="utf-8", newline="\n")
        if output_rel is not None:
            _publish(staged_csv, out_dir / csv_rel)
        _publish(staged_json, out_dir / json_rel)
        return FileOutcome(
            rel,
            result.status,
            pf.reader,
            len(result.points) if result.status is Status.CONVERTED else 0,
            tuple(p.describe() for p in result.problems),
            output_rel,
            json_rel,
        )
    except Exception as exc:  # one file must never stop the batch
        message = f"{type(exc).__name__}: {exc}"
        record = error_record(
            template=template,
            source_relative=rel,
            source_sha256=source_sha,
            message=message,
            created_utc=created,
        )
        staged_csv.unlink(missing_ok=True)
        final_json = out_dir / json_rel
        final_json.parent.mkdir(parents=True, exist_ok=True)
        if not final_json.exists():
            final_json.write_text(dumps(record), encoding="utf-8", newline="\n")
        return FileOutcome(rel, Status.ERROR, None, 0, (message,), None, json_rel)


def _posix(path: Path | None) -> str:
    return "" if path is None else path.as_posix()


def _write_summary(report: BatchReport, path: Path, template: Template) -> None:
    with path.open("x", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(SUMMARY_COLUMNS)
        for o in report.outcomes:
            writer.writerow(
                [
                    _posix(o.source),
                    o.status.value,
                    o.reader or "",
                    f"{template.id}.v{template.version}",
                    o.points,
                    len(o.problems),
                    o.problems[0] if o.problems else "",
                    _posix(o.output),
                    _posix(o.provenance),
                ]
            )
