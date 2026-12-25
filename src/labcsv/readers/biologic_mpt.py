"""BioLogic EC-Lab text export (.mpt) reader.

Layout (tab-separated table below a free-text preamble):

    EC-Lab ASCII FILE                       <- signature (or BT-Lab ASCII FILE)
    Nb header lines : 61                    <- line 61 is the column header
                                            <- blank
    Chronoamperometry / Chronocoulometry    <- technique
                                            <- blank
    Run on channel : 1 (SN 0000)            <- "key : value"
    Saved on :
    <TAB>File : run_01_CA_C01.mpr           <- indented: belongs to the line above
    EC-Lab for windows v11.27 (software)    <- text without a separator
    Ns                  0         1         <- parameters: columns of 20 characters,
    Ei (V)              0.050     1.600        one value per sequence
    vs.                 Ref       Ref       <- belongs to the parameter above
    Modify on : 05/05/2022 16:10            <- optional: parameters changed later
    ti (h:m:s)          0:04:0.0000
    Number of loops : 2                     <- optional: point ranges, from 0
    Loop 0 from point number 0 to 19
    Loop 1 from point number 20 to 39
                                            <- blank
    mode<TAB>...<TAB>time/s<TAB>...<TAB>    <- column header, often one extra tab
    2<TAB>...<TAB>0.0E+000<TAB>...          <- data rows, without the extra tab

The number on line 2 counts every line up to and including the column header.
With ``Nb header lines : 3`` there is no preamble at all.

Line accounting: the signature, the count line and the column header are
``header``; other preamble lines are ``meta`` or ``blank``; data rows are
``data``. A row with the wrong number of fields, a last field that was cut off
and a loop line that does not fit the others are ``issue``. If the column header
is not where line 2 says, nothing is read as data: the reason is a warning, the
lines are ``issue``, and the file has no table.

The last loop range is the only row count in the format; it is kept as the
declared row count, so that a truncated file can be detected.

Metadata keys are the names in the file, with these additions, because the
same name can occur more than once without a contradiction:

- ``Technique``: the text of line 4;
- ``Saved on / File``: an indented line under ``Saved on``;
- ``Ei (V) vs.``: the ``vs.`` line below ``Ei (V)``;
- ``Comments #2``: the second line of that name;
- ``Modify on #2 / E1 (V)``: a parameter in the second ``Modify on`` block.

Several sequences are joined with `` | ``; a sequence without a value is empty.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from labcsv.lines import LineKind, SourceLine
from labcsv.readers.base import Block, MetaValue, ParsedFile, RawRow
from labcsv.sniff import (
    CP1252_FALLBACK,
    decide_decimal,
    decode_bytes,
    is_numeric_cell,
    numeric_cells,
    split_lines,
)

SIGNATURES = ("EC-Lab ASCII FILE", "BT-Lab ASCII FILE")
BLOCK_ID = "0"
TECHNIQUE = "Technique"
_TAB = "\t"

_HEADER_COUNT = re.compile(r"Nb header lines\s*:\s*(?P<n>\S.*?)\s*")
# No export has more lines than this, and int() accepts every such text.
_COUNT = re.compile(r"[0-9]{1,9}")
_KEY_VALUE = re.compile(r"(?P<key>\S.*?) :(?: (?P<value>.*))?")
_VERSION = re.compile(r"(?P<key>\S.*?) (?P<value>v[0-9]\S* \((?:software|firmware)\))")
_LOOP = re.compile(
    r"Loop (?P<i>[0-9]{1,9}) from point number (?P<a>[0-9]{1,9}) to (?P<b>[0-9]{1,9})"
)
_LOOPS = "Number of loops"
_MODIFIED = "Modify on"
# Names that fill several lines or start a block; repeating is not a conflict.
_REPEATABLE = frozenset({"Comments", _MODIFIED})
_FIXED_FORM = re.compile(r"9[.,]9+E\+999")
_WIDTH = 20  # characters per parameter column
# The only characters outside ASCII that the format itself writes: micro sign,
# superscript two and three, degree sign.
_FORMAT_CHARACTERS = frozenset(map(chr, (0xB5, 0xB2, 0xB3, 0xB0)))


class BiologicMptReader:
    name = "biologic_mpt"

    def can_read(self, head: str) -> bool:
        """The first non-blank line is the signature, whatever the line endings."""
        lines, _ = split_lines(head.lstrip(chr(0xFEFF)))
        first = next((ln.strip() for ln in lines if ln.strip()), "")
        return first in SIGNATURES

    def read(self, path: Path) -> ParsedFile:
        decoded = decode_bytes(path.read_bytes())
        lines, ending = split_lines(decoded.text)
        warnings = list(decoded.warnings)
        if all(c in _FORMAT_CHARACTERS for c in decoded.text if not c.isascii()):
            # cp1252 is the usual encoding of these files. It stays a warning
            # when the text has other characters, which could come from another
            # Windows code page.
            warnings = [w for w in warnings if w != CP1252_FALLBACK]
        if ending == "mixed":
            warnings.append("mixed line endings")

        columns: tuple[str, ...] = ()
        rows: list[RawRow] = []
        preamble = _Preamble()
        header, reason, culprit = _find_header(lines)
        if reason is not None:
            # First, so that a report shows the cause and not a side effect.
            warnings.insert(0, reason)
            source = _without_table(lines, header, reason, culprit, preamble)
        else:
            assert header is not None
            columns = _column_names(lines[header])
            source = [SourceLine(i + 1, lines[i], LineKind.HEADER) for i in range(2)]
            source += preamble.read(lines, 2, header)
            source.append(SourceLine(header + 1, lines[header], LineKind.HEADER, BLOCK_ID))
            for i in range(header + 1, len(lines)):
                source.append(_data_line(i + 1, lines[i], len(columns), rows))
            reason = _cut_in_last_field(rows)
            if reason is not None:
                cut = rows.pop().line
                source[cut - 1] = SourceLine(cut, lines[cut - 1], LineKind.ISSUE, BLOCK_ID, reason)
        warnings += preamble.warnings

        blocks: tuple[Block, ...] = ()
        if columns:
            blocks = (
                Block(
                    id=BLOCK_ID,
                    header_line=None if header is None else header + 1,
                    columns=columns,
                    units=None,
                    unit_line=None,
                    rows=tuple(rows),
                    declared_rows=preamble.declared_rows,
                ),
            )
        decimal, ambiguities = decide_decimal(numeric_cells([r.cells for r in rows]))
        return ParsedFile(
            path=path,
            reader=self.name,
            encoding=decoded.encoding,
            has_bom=decoded.has_bom,
            delimiter=_TAB,
            decimal=decimal,
            lines=tuple(source),
            blocks=blocks,
            meta=preamble.meta,
            warnings=tuple(warnings),
            ambiguities=tuple(ambiguities),
            line_ending=ending,
            source_lines=len(lines),
        )


# --------------------------------------------------------------------------- column header


def _find_header(lines: list[str]) -> tuple[int | None, str | None, int]:
    """``(index of the column header, reason, index of the line at fault)``.

    The position comes from line 2 only; it is checked, never searched for.
    With a reason, the index is ``None`` unless line 2 points into the file.
    """
    if not lines or lines[0].strip() not in SIGNATURES:
        reason = "line 1 is not the EC-Lab signature: lines were added above it"
        return None, f"{reason}, so the header count on line 2 does not apply", 0
    text = lines[1] if len(lines) > 1 else ""
    m = _HEADER_COUNT.fullmatch(text)
    if m is None:
        return None, "line 2 does not give the number of header lines ('Nb header lines : N')", 1
    if _COUNT.fullmatch(m["n"]) is None:
        return None, "line 2: the number of header lines is not a usable number", 1
    n = int(m["n"])
    if n < 3:
        return None, f"line 2 gives {n} header lines; the smallest possible number is 3", 1
    if n > len(lines):
        reason = f"line 2 gives {n} header lines but the file has only {len(lines)} lines"
        return None, f"{reason} (truncated file?)", 1
    problem = _header_problem(lines[n - 1])
    if problem is not None:
        reason = f"line {n} should be the column header (line 2 gives {n} header lines)"
        return n - 1, f"{reason}, but it {problem}", n - 1
    return n - 1, None, n - 1


def _column_names(raw: str) -> tuple[str, ...]:
    """Names of the header row, without the one extra trailing tab it often has."""
    names = [c.strip() for c in raw.split(_TAB)]
    if len(names) > 1 and not names[-1]:
        names.pop()
    return tuple(names)


def _header_problem(raw: str) -> str | None:
    """Why this line cannot be the column header. The text itself is not quoted."""
    if not raw.strip():
        return "is blank"
    names = _column_names(raw)
    if len(names) < 2:
        return "has no tab-separated column names"
    if any(is_numeric_cell(name) for name in names):
        return "holds numbers"
    if "" in names:
        return f"has no name for column {names.index('') + 1}"
    if len(set(names)) != len(names):
        return "has duplicate column names"
    return None


def _without_table(
    lines: list[str], header: int | None, reason: str, culprit: int, preamble: _Preamble
) -> list[SourceLine]:
    """Classify a file whose column header was not found; no line becomes data."""
    end = 0 if header is None else header
    source = [SourceLine(i + 1, lines[i], LineKind.HEADER) for i in range(min(2, end))]
    source += preamble.read(lines, 2, end)
    for i in range(len(source), len(lines)):
        if i == culprit:
            source.append(SourceLine(i + 1, lines[i], LineKind.ISSUE, None, reason))
        elif i == 0:
            source.append(SourceLine(i + 1, lines[i], LineKind.HEADER))
        elif not lines[i].strip():
            source.append(SourceLine(i + 1, lines[i], LineKind.BLANK))
        else:
            unread = "not read: the column header was not found"
            source.append(SourceLine(i + 1, lines[i], LineKind.ISSUE, None, unread))
    return source


def _data_line(number: int, raw: str, width: int, rows: list[RawRow]) -> SourceLine:
    # Tabs alone are a row of empty cells, not a blank line.
    if not raw.strip() and _TAB not in raw:
        return SourceLine(number, raw, LineKind.BLANK, BLOCK_ID)
    cells = tuple(raw.split(_TAB))
    if len(cells) != width:
        reason = f"expected {width} fields, found {len(cells)}"
        return SourceLine(number, raw, LineKind.ISSUE, BLOCK_ID, reason)
    rows.append(RawRow(number, cells))
    return SourceLine(number, raw, LineKind.DATA, BLOCK_ID)


def _cut_in_last_field(rows: list[RawRow]) -> str | None:
    """Why the last row looks cut inside its last field, else ``None``.

    Such a row still has the right number of fields, but ``2.50E-001`` cut to
    ``2.50E-00`` or ``2.5`` is another number. It shows only if all rows above
    write the last column in one form, with an exponent of three digits and
    always as many digits before it. The usual exports do. Numbers of varying
    length give no sign.
    """
    *above, last = [_form(row.cells[-1]) for row in rows] or [""]
    forms = set(above)
    if len(forms) != 1:
        return None
    (form,) = forms
    if _FIXED_FORM.fullmatch(form) is None or last == form or not form.startswith(last):
        return None
    text = rows[-1].cells[-1].strip()
    return f"the last field {text!r} is shorter than in every row above (truncated file?)"


def _form(cell: str) -> str:
    """``-2.50E-001`` -> ``9.99E+999``."""
    return re.sub("[0-9]", "9", cell.strip().removeprefix("-")).replace("E-", "E+")


# --------------------------------------------------------------------------- preamble


@dataclass
class _Preamble:
    """Metadata of the lines between the count line and the column header."""

    meta: dict[str, MetaValue] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    declared_rows: int | None = None
    _block: str = ""  # key of the "Modify on" block we are in
    _parents: list[tuple[int, str]] = field(default_factory=list)  # (indent, key)
    _parameter: str = ""  # the parameter a following "vs." belongs to
    _modified: list[int] = field(default_factory=list)
    _loops: list[tuple[int, int, int, int]] = field(default_factory=list)  # line, i, a, b

    def read(self, lines: list[str], start: int, end: int) -> list[SourceLine]:
        """Classify ``lines[start:end]`` and collect their metadata."""
        source: list[SourceLine] = []
        technique = None
        if end >= 5 and not lines[2].strip() and lines[3].strip() and not lines[4].strip():
            technique = 3
            self.meta[TECHNIQUE] = MetaValue(lines[3].strip(), 4)
        elif end > 2:
            self.warnings.append("line 4 does not hold the technique name as expected")
        for i in range(start, end):
            raw, number = lines[i], i + 1
            if not raw.strip():
                self._block, self._parameter, self._parents = "", "", []
                source.append(SourceLine(number, raw, LineKind.BLANK))
                continue
            reason = None if i == technique else self._line(number, raw)
            kind = LineKind.META if reason is None else LineKind.ISSUE
            source.append(SourceLine(number, raw, kind, None, reason))
        self._check_loops(source, start)
        if self._modified:
            where = _some(self._modified)
            self.warnings.append(
                f"parameters were changed during the run ({_MODIFIED!r}, {where}); "
                "the parameters listed first do not apply to every point"
            )
        return source

    def _line(self, number: int, raw: str) -> str | None:
        """Read one line; the return value is the reason if it is an issue."""
        text = raw.strip()
        indent = len(raw) - len(raw.lstrip())
        loop = _LOOP.fullmatch(text)
        if loop is not None:
            self._loops.append((number, int(loop["i"]), int(loop["a"]), int(loop["b"])))
            return None
        while self._parents and self._parents[-1][0] >= indent:
            self._parents.pop()
        parent = "".join(f"{key} / " for _, key in self._parents)

        pair = _KEY_VALUE.fullmatch(text)
        if pair is not None:
            name, value = pair["key"], (pair["value"] or "").strip()
            self._parameter = ""
            if name == _MODIFIED and indent == 0:
                self._modified.append(number)
                self._block = ""
            key = f"{self._block}{parent}{name}"
            stored, reason = self._put(key, value, number, name in _REPEATABLE)
            if name == _MODIFIED and indent == 0:
                self._block = f"{stored} / "
            self._parents.append((indent, name))
            return reason

        if indent == 0 and _TAB in raw:
            return "tab-separated fields above the column header"
        self._parents.append((indent, text))
        version = _VERSION.fullmatch(text)
        if version is not None:  # "EC-Lab for windows v11.27 (software)"
            return self._put(parent + version["key"], version["value"], number, False)[1]
        parameter = _parameter(raw)
        if parameter is not None:
            name, value = parameter
            if name == "vs." and self._parameter:
                name = f"{self._parameter} vs."
            else:
                self._parameter = name
            return self._put(self._block + name, value, number, True)[1]
        return None

    def _put(self, key: str, value: str, number: int, repeatable: bool) -> tuple[str, str | None]:
        """Store a value; ``(key used, reason if it contradicts an earlier line)``."""
        known = self.meta.get(key)
        if known is not None and repeatable:
            n = 2
            while f"{key} #{n}" in self.meta:
                n += 1
            key, known = f"{key} #{n}", None
        if known is None:
            self.meta[key] = MetaValue(value, number)
            return key, None
        if known.value == value:
            self.warnings.append(f"line {number}: duplicate parameter {key!r}")
            return key, None
        # The values are not repeated here: they may be masked by --redact.
        return key, (
            f"parameter {key!r} repeats with a different value (line {known.line} is kept)"
        )

    def _check_loops(self, source: list[SourceLine], start: int) -> None:
        """Take the row count from the loop ranges if they fit together."""
        count = self.meta.get(_LOOPS)
        if count is None and not self._loops:
            return

        def issue(number: int, reason: str) -> None:
            line = source[number - 1 - start]
            source[number - 1 - start] = SourceLine(number, line.raw, LineKind.ISSUE, None, reason)

        fits = True
        following = 0
        for index, (number, i, first, last) in enumerate(self._loops):
            if i != index or first != following or last < first:
                issue(number, "loop range does not follow the one before it")
                fits = False
            following = last + 1
        number = self._loops[0][0] if count is None else count.line
        if count is None or not _COUNT.fullmatch(count.value):
            issue(number, f"no usable {_LOOPS!r} for the loop ranges")
        elif int(count.value) != len(self._loops):
            issue(number, f"{_LOOPS} is {int(count.value)} but {len(self._loops)} are listed")
        elif fits and self._loops:
            self.declared_rows = following


def _parameter(raw: str) -> tuple[str, str] | None:
    """``(name, values)`` of a parameter line with columns of 20 characters.

    The line is padded to full columns, or at least two spaces end the name.
    ``Command interpretor v11.27 (firmware)`` also has a space there but is
    neither.
    """
    if len(raw) <= _WIDTH or raw[0].isspace() or raw[_WIDTH - 1] != " ":
        return None
    padded = len(raw) % _WIDTH == 0 and raw[-1] == " "
    if not padded and raw[_WIDTH - 2] != " ":
        return None
    rest = raw[_WIDTH:]
    cells = [rest[k : k + _WIDTH] for k in range(0, len(rest), _WIDTH)]
    aligned = all(
        not c.strip() or (c[0] != " " and (len(c) < _WIDTH or c[-1] == " ")) for c in cells
    )
    value = " | ".join(c.strip() for c in cells) if aligned else rest.strip()
    return raw[:_WIDTH].strip(), value


def _some(numbers: list[int], limit: int = 5) -> str:
    """``line 7`` or ``lines 7, 8, 9, 10, 11, ...``."""
    shown = ", ".join(str(n) for n in numbers[:limit])
    more = ", ..." if len(numbers) > limit else ""
    return f"line{'s' if len(numbers) > 1 else ''} {shown}{more}"
