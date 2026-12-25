"""Python interface: convert one file and use the result in code.

    import labcsv

    result = labcsv.convert("run1.DTA", "templates/gamry-dta-cv.v1.json")
    print(result.report())
    df = result.to_pandas()          # only if the file was converted

The same rules apply as on the command line (docs/data-contract.md): bad data
never raises, it gives a ``needs_review`` or ``unsupported`` result, and the
data of a file that is not ``converted`` is only handed out on request
(``allow_review=True``). For folders, summaries and provenance files on disk,
use ``labcsv convert``.
"""

from __future__ import annotations

import importlib
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from labcsv.convert import (
    AUX_PREFIX,
    ConversionResult,
    Problem,
    Status,
    convert_parsed,
    output_columns,
    write_standard_csv,
)
from labcsv.numbers import DecimalMark
from labcsv.provenance import build_record, sha256_file
from labcsv.readers import read_file
from labcsv.readers.base import ParsedFile
from labcsv.template import Template
from labcsv.template import load_template as _load_template

PathLike = str | os.PathLike[str]
Cell = str | int | Decimal | None

_NUMBER_COLUMNS = ("time_s", "potential_V", "current_A")
_INTEGER_COLUMNS = ("source_line", "seq")
_MAX_LISTED = 10


class NotConvertedError(ValueError):
    """The data of a file that is not ``converted`` was requested."""

    def __init__(self, result: Result) -> None:
        self.result = result
        lines = [f"{result.source.name} is {result.status.value}, not converted"]
        lines += [f"  - {p.describe()}" for p in result.problems[:_MAX_LISTED]]
        if len(result.problems) > _MAX_LISTED:
            lines.append(f"  - ... {len(result.problems) - _MAX_LISTED} more problems")
        if result.status is Status.NEEDS_REVIEW:
            lines.append("pass allow_review=True to look at the data anyway")
        super().__init__("\n".join(lines))


def load_template(path: PathLike) -> Template:
    """Load and validate a template file (``<id>.v<version>.json``)."""
    return _load_template(Path(path))


@dataclass(frozen=True)
class Result:
    """The outcome of converting one file.

    ``status`` decides what may be used: only a ``converted`` file gives its
    data without ``allow_review=True``. ``problems`` says why a file was not
    converted, each with its source line and column where known.
    """

    source: Path
    sha256: str
    template: Template = field(repr=False)
    conversion: ConversionResult = field(repr=False)
    parsed: ParsedFile = field(repr=False)

    # ----------------------------------------------------------------- state

    @property
    def status(self) -> Status:
        return self.conversion.status

    @property
    def ok(self) -> bool:
        """True only for a ``converted`` file."""
        return self.status is Status.CONVERTED

    @property
    def file_id(self) -> str:
        return self.conversion.file_id

    @property
    def problems(self) -> tuple[Problem, ...]:
        return self.conversion.problems

    @property
    def warnings(self) -> tuple[str, ...]:
        return self.conversion.warnings

    @property
    def points(self) -> int:
        return len(self.conversion.points)

    @property
    def columns(self) -> list[str]:
        """Standard column names, in output order (``aux__`` columns last)."""
        return output_columns(self.conversion)

    def __repr__(self) -> str:
        return f"<labcsv.Result {self.status.value} {self.source.name!r}, {self.points} points>"

    def report(self) -> str:
        """A short human-readable account, like one entry of ``labcsv check``."""
        c = self.conversion
        head = f"{self.source.name}: {self.status.value}"
        if self.ok:
            origin = f" from {c.decimal_origin}" if c.decimal_origin else ""
            head += f", {self.points} points, decimal {c.decimal!r}{origin}"
        lines = [head, f"template: {self.template.id} v{self.template.version}"]
        lines += [f"  - {p.describe()}" for p in self.problems[:_MAX_LISTED]]
        if len(self.problems) > _MAX_LISTED:
            lines.append(f"  - ... {len(self.problems) - _MAX_LISTED} more problems")
        reasons = {p.reason for p in self.problems}
        lines += [f"  warning: {w}" for w in self.warnings if w not in reasons]
        return "\n".join(lines)

    # ----------------------------------------------------------------- data

    def _require(self, allow_review: bool) -> None:
        if self.ok or (allow_review and self.status is Status.NEEDS_REVIEW):
            return
        raise NotConvertedError(self)

    def rows(self, *, allow_review: bool = False) -> list[dict[str, Cell]]:
        """One dict per point, keyed by the standard columns.

        Values are exact: SI values are ``Decimal`` (``None`` for an empty
        cell or a missing-value code declared in the template),
        ``source_line`` and ``seq`` are ``int``, ``aux__`` columns keep the raw
        source text. Raises ``NotConvertedError`` unless the file was
        converted, or it needs review and ``allow_review`` is true.
        """
        self._require(allow_review)
        c = self.conversion
        out: list[dict[str, Cell]] = []
        for p in c.points:
            row: dict[str, Cell] = {
                "measurement_id": c.measurement_id(p.block_id),
                "file_id": c.file_id,
                "source_line": p.source_line,
                "block_id": p.block_id,
                "seq": p.seq,
            }
            for name in _NUMBER_COLUMNS:
                row[name] = p.values.get(name)
            for name in c.aux_columns:
                row[AUX_PREFIX + name] = p.aux[name]
            out.append(row)
        return out

    def to_pandas(self, *, allow_review: bool = False) -> Any:
        """The points as a ``pandas.DataFrame`` (needs pandas).

        SI columns become ``float64`` (a missing value becomes ``NaN``), so they
        lose the exactness of ``rows()``. ``source_line`` and ``seq`` are
        integers, every other column is text. ``DataFrame.attrs["labcsv"]``
        records the source, its SHA-256, the status and the template.
        """
        self._require(allow_review)
        try:
            pd = importlib.import_module("pandas")
        except ImportError:
            raise ImportError(
                'to_pandas() needs pandas: python -m pip install "labcsv-trace[pandas]"'
            ) from None
        rows = self.rows(allow_review=allow_review)
        data: dict[str, Any] = {}
        for name in self.columns:
            values = [r[name] for r in rows]
            if name in _NUMBER_COLUMNS:
                floats = [float("nan") if v is None else float(v) for v in values]
                data[name] = pd.Series(floats, dtype="float64")
            elif name in _INTEGER_COLUMNS:
                data[name] = pd.Series(values, dtype="int64")
            else:
                data[name] = pd.Series(values, dtype="object")
        frame = pd.DataFrame(data, columns=self.columns)
        frame.attrs["labcsv"] = {
            "source": str(self.source),
            "sha256": self.sha256,
            "status": self.status.value,
            "template": f"{self.template.id}.v{self.template.version}",
        }
        return frame

    def write_csv(self, path: PathLike) -> Path:
        """Write the standard CSV. Only for converted files; never overwrites."""
        self._require(allow_review=False)
        target = Path(path)
        write_standard_csv(self.conversion, target)
        return target

    def provenance(self, *, redact: bool = False) -> dict[str, Any]:
        """The provenance record of this conversion (docs/data-contract.md).

        ``output`` is ``null``: the record describes the conversion, not a file
        written from it. ``source.path_relative`` is the file name.
        """
        return build_record(
            pf=self.parsed,
            template=self.template,
            result=self.conversion,
            source_relative=Path(self.source.name),
            source_sha256=self.sha256,
            output_relative=None,
            output_sha256=None,
            redact=redact,
        )


def convert(
    path: PathLike,
    template: Template | PathLike,
    *,
    decimal: DecimalMark | None = None,
    values: Mapping[str, str] | None = None,
) -> Result:
    """Convert one file with a template; nothing is written.

    ``decimal`` and ``values`` are the ``--decimal`` and ``--set`` options of
    the command line. Bad data never raises: look at ``result.status``. A
    missing or unreadable file raises ``OSError``; an invalid template raises
    ``labcsv.TemplateError``.
    """
    if decimal not in (None, ".", ","):
        raise ValueError(f"decimal must be '.' or ',', got {decimal!r}")
    source = Path(path)
    if source.is_dir():
        raise IsADirectoryError(f"{source} is a folder; use labcsv convert for folders")
    tpl = template if isinstance(template, Template) else load_template(template)
    sha = sha256_file(source)
    parsed = read_file(source)
    conversion = convert_parsed(
        parsed, tpl, file_id=sha[:12], user_values=dict(values or {}), decimal=decimal
    )
    return Result(source, sha, tpl, conversion, parsed)
