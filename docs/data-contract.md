# Data contract (v0.1)

This document is the reference for LabCSV's output. Changes to it are
breaking changes and must be noted in `CHANGELOG.md`.

## Standard output CSV: electrochemistry profile

| Column | Type | Meaning |
|---|---|---|
| `measurement_id` | str | Stable id for file + block |
| `file_id` | str | First 12 hex characters of the source file's SHA-256 |
| `source_line` | int | 1-based line number in the source file |
| `block_id` | str | Gamry: `CURVE`, `CURVE2`, …; EC-Lab and generic tables: `0` |
| `seq` | int | Point order inside the block. **Source order is never changed.** |
| `time_s` | float | Elapsed time in seconds |
| `potential_V` | float | Measured potential in volts (Gamry: `Vf`, EC-Lab: `Ewe/V`), against the recorded reference. Unit conversion never changes the reference. |
| `current_A` | float | Measured current in amperes (Gamry: `Im`, EC-Lab: `I/mA` or `<I>/mA`) |
| `aux__<source name>` | str/float | Auxiliary channels, kept with their source name and source unit |

Output CSV always uses `,` as delimiter, `.` as decimal mark, UTF-8 without BOM
and `\n` line endings.

Values are written exactly as computed (`Decimal`), e.g. `0.500` or
`-2.34197E-8`; any CSV reader parses both forms. An empty source cell is
written as an empty field and counted in the provenance record
(`missing_cells`); it is never turned into `0`. A cell that holds a
missing-value code declared in the template (`missing_values`, e.g. `NaN` or
`-999`; see [template-format.md](template-format.md)) is also written as an
empty field and counted separately (`missing_codes`). A code the template does
not declare gets no special treatment: `NaN` is not a number and makes the file
`needs_review`, and `-999` is read as a number.

Auxiliary (`aux__`) columns keep the **raw source text**, including the source
decimal mark and unit.

## File states

| State | Meaning | Output CSV written? |
|---|---|---|
| `converted` | No problem of any kind | yes |
| `needs_review` | Template drift, issue line, unparseable, ambiguous or out-of-range cell, decimal mark decided by nobody, date and time in a time column, fewer rows than declared, no data rows, repeated table name, selected tables with different columns or units (only those like the first one are converted), point flagged by the instrument (Gamry `Over`, EC-Lab `error`), last field cut off (EC-Lab), missing per-file value, conflicting metadata (including one key repeated with different values) | no |
| `unsupported` | No table (also an EC-Lab file whose column header is not where line 2 says), or no table selected by the template | no |
| `error` | Unexpected exception (a bug: please open an issue) | no |

A warning does not change the state. `labcsv convert` shows the number of
warnings of each converted file (`(204 points, 1 warning)`); their text is under
`warnings` in the provenance record.

A provenance record and a summary row are written for every state. One file's
problem never stops the others.

## Output folder

`labcsv convert PATH --template T --out DIR` requires `DIR` to be new or
empty. For each source `a/run1.DTA` it writes `a/run1.csv` (only if
`converted`) and `a/run1.provenance.json`, plus one `summary.csv`. Two sources
that would get the same output name (`run.csv` and `run.DTA`) both keep their
full name (`run.csv.csv`, `run.DTA.csv`). A name that is still taken (by
another output, by `summary.csv` or by a folder; case is ignored) gets `~2`,
`~3`, ... (`Summary` becomes `Summary~2.csv`). Sources are processed in
code-point order of their relative path, the same on every platform. Hidden
files and the output folder itself are skipped. Outputs are written to `DIR/.staging/` and moved into place
when complete.

## Provenance record (`<file>.provenance.json`)

```json
{
  "labcsv_version": "0.1.0",
  "status": "converted",
  "reader": "generic",
  "template": {"id": "ec-semicolon-ms-mV-mA", "version": 1},
  "source": {
    "path_relative": "a/run.csv", "sha256": "...", "file_id": "2296d04995ba",
    "encoding": "utf-8", "has_bom": false, "line_ending": "LF",
    "delimiter": ";", "decimal_detected": ","
  },
  "output": {"path_relative": "a/run.csv", "sha256": "..."},
  "decimal_used": {"mark": ",", "origin": "template"},
  "fields": {
    "current_A": {"source_column": "I/mA", "quantity": "current", "from_unit": "mA", "factor": "0.001"}
  },
  "aux_columns": [],
  "conditions": {"reference_electrode": {"value": "unknown", "origin": "template"}},
  "conflicts": {},
  "metadata": {"Sample": {"value": "S12", "line": 1}},
  "redacted": false,
  "lines": {"total": 4, "header": 1, "meta": 0, "blank": 0, "data": 3, "issue": 0},
  "tables": [{"id": "0", "selected": true, "header_line": 1, "unit_line": null,
              "declared_rows": null, "read_rows": 3}],
  "points": 3,
  "missing_cells": 0,
  "drift": [],
  "problems": [],
  "warnings": [],
  "ambiguities": [],
  "created_utc": "2027-01-05T10:00:00Z"
}
```

- `origin` is always one of `file`, `template`, `user`.
- Factors are written as exact decimal strings.
- With the same input and settings, every field except `created_utc` is
  identical between runs (tested byte for byte).
- `lines` adds up: `total = header + meta + blank + data + issue`, where
  `total` is the number of lines in the decoded source text, counted apart
  from the classification.
- `missing_cells` counts the mapped cells that are empty in the source (nothing
  but whitespace), and only those.
- `missing_codes` counts the mapped cells that held a declared missing-value
  code, by code and target field, e.g.
  `{"NaN": {"current_A": 2}, "-999": {}}`: two cells with `NaN` in the column
  of `current_A`, none with `-999`. The key is present only if the template
  declares `missing_values`; it is `{}` if the template does not fit the file,
  since no cell was read. In a `converted` file, the empty fields in the SI
  columns of the mapped fields number exactly `missing_cells` plus all counts in
  `missing_codes`. `source_line` leads from each of them to the source text.
- With declared codes, `decimal_detected` and `ambiguities` describe the file
  with the matched cells left out. `labcsv inspect` uses no template and shows
  the file with every cell counted.
- `flagged_points` counts the points the instrument marked: Gamry `Over` that is
  not all dots and EC-Lab `error` that is not `0`. Each of them is a problem
  (`needs_review`, see [supported-exports.md](supported-exports.md)).
- `output` is `null` unless the file was `converted`.
- `--redact` masks metadata whose key contains SERIAL, OPERATOR, USER, AUTHOR,
  OWNER, PSTAT, COMPUTER or HOST, and any value that looks like an absolute
  path; the line number stays. In EC-Lab files it also masks `User`, `File`,
  `Directory`, `Host`, `Address`, `Device`, `Run on channel`,
  `Loaded Setting File` and `Comments`, and a serial number such as `SN 0763`
  taken from them. The same values are masked wherever else they
  appear: other metadata, conditions and conflicts (also a `--set` value whose name is one of
  these keys), problems, warnings, error records and `summary.csv`.
  Limits: a metadata or condition value that equals a masked one is masked too,
  except numbers of up to three characters. Inside longer text a value is masked
  where it is quoted, or where it is a whole word of at least four characters
  with a letter in it (or an IP address). So `Bob` stays in `made by Bob`, and a
  serial number stays if it is spelled in another way (`0763` or `SN0763` for
  `SN 0763`). Absolute paths are masked whole, spaces included; text that only
  looks like one is masked as well, such as the end of `kOhm /mol/kg`. Line
  numbers and column names stay. Read a record before you share it.
  `source.path_relative` is always relative to the input folder. Names of files
  and folders below the input folder are not masked, and `aux__` columns are not
  changed: rename a file whose own name identifies somebody.
- A file that raised an unexpected exception gets a minimal record with
  `status: "error"` and the exception text.

## Conditions and per-file values

A condition (e.g. `reference_electrode`) can come from the template, from the
file (the metadata key named by the template's `from_file`, else a key of the
same name, else `potential_reference` from the unit row) or from the user
(`--set key=value`). File values carry `file_key` and `line` in the record. The recorded
value follows user > file > template, but a file value that differs from a
template or user value is a **conflict**: all values are recorded and the file
is `needs_review`. Names listed in `per_file_required` must come from the file
or the user; otherwise the file is `needs_review`. A template value never
stands in for them.

The decimal mark used for conversion comes from the user (`--decimal`), else
the template, else the file; its origin is recorded. If none of them decides
it, the file's ambiguity and every mapped cell containing `.` or `,` are
problems: cells are never read each with its own mark.

A decided mark can still be wrong for a file: `1.234` read with `.` could be
1234. The file is `needs_review` when both of these hold, and the problem names
the line and column of the contrary cell:

- no converted value shows the mark clearly. Those with a separator could all
  have it for thousands (`1.234`, `2.500`). One value such as `0.5` or `1.234E0`
  is enough to settle it, and values without any separator are not at risk;
- another cell points to the other mark. In a column that is not converted, or
  in a table the template does not select, this is a number that cannot be read
  with the mark in use (`0,5`, `1.234,5` or `1.234.567` against `.`), and the
  column must be numeric: at least half of its filled cells are numbers or
  missing-value tokens. `1,234` does not count there, since its comma may
  separate thousands. In a converted column it is a declared missing-value code
  written with the other mark (`-999,0`, also `9,999`).

A column of pairs such as `1,2` cannot be told from numbers and counts as one.
Text columns, dates and the metadata above the table are not examined.

## Format detection (generic reader)

| Setting | Rule | When undecided |
|---|---|---|
| Encoding | UTF-8/UTF-16 BOM → UTF-8 → cp1252 → latin-1 | fallbacks are warnings |
| Line endings | split only on CRLF, CR, LF | `mixed` is a warning |
| Delimiter | `,` `;` or tab, CSV quoting; the candidate with the most numeric rows of equal width wins, then the higher share of numeric cells | tie → ambiguity |
| Data start | first numeric row with the table width; missing-value tokens (`NaN`, `-`, `n/a`, `inf`) count with the numbers. Labelled rows such as `Potential window,-0.5,0.5` followed by a text header are metadata (one warning per row), but only when no header sits above them and the rows under that header are not labelled themselves | no table → `unsupported` |
| Header / unit row | the text row above the data; if it looks like units (also `mV vs. Ag/AgCl`, `mA/cm2`; a reference only after a potential unit) and another text row of the same width is above it, that one is the header | no header → columns `column_1…`, warning |
| Decimal mark | the only mark under which every number cell of the numeric columns parses (text such as `NaN` and cells with a missing-value code declared in the template are ignored); at least one value must be unambiguous. Gamry files: columns are compared within each table | ambiguity |

Line accounting for the generic reader: lines above the header are `meta` or
`blank`; header and unit rows are `header`; from the first data row on, a line
is `data` (table width), `blank`, or `issue` with a reason (wrong field count,
unbalanced quotes or another CSV error, named). A metadata line whose key
already appeared with a different value is also an `issue`; the first value
is kept. Lines are never dropped.

EC-Lab files (`.mpt`) do not use this detection except for encoding, line
endings and the decimal mark. The delimiter is the tab and the position of the
column header is given on line 2. Signature, count line and column header are
`header`; the other lines above the table are `meta` or `blank`; a loop range that
does not follow the one before it, a parameter repeated with another value and a
row of the wrong width are `issue`. If the column header is not found, no line is
`data`, and the lines that were not read are `issue`.

## Number parsing

- Negative sign: `-` (U+002D) and `−` (U+2212).
- Scientific notation is accepted with either decimal mark (`1,5E-004`).
- Thousands separators are never removed without an explicit decision.
- An exponent of more than six digits, leading zeros aside, is out of range,
  also after a zero (`0E9999999`). For format detection such a cell still counts
  as a number, so its row stays a data row and the problem names the cell.
- The SI value must be zero or have a size of at least `1E-307` and below
  `1E+308`; otherwise the file is `needs_review`. The columns are read as
  float64, which turns values above about `1.8E+308` into infinity, loses digits
  below about `2.2E-308` and ends in zero. The limits are round numbers just
  inside that range, so a few values that float64 could still hold are refused
  too. Neither limit depends on the platform.
- A date and time (`11/20/2024 11:38:41.707`) in a time column is not converted.
  All such cells of a column are reported as one problem with their number and the
  first line.
- A value whose meaning depends on the decimal mark (`1,234`) needs a
  profile, template or user decision; otherwise the file is `needs_review`.
