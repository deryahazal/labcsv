# Supported exports

Status values: **tested** (real exports from a lab, with independently checked
points), **beta** (documented format and public samples only), **planned**.

| Format | Instrument / software | Export settings | Templates | Status | Samples | Tested by |
|---|---|---|---|---|---|---|
| Generic CSV/TSV | any | one table; `,` `;` or tab; `.` or `,` decimal; optional unit row | `ec-*` in `templates/` | beta | `examples/demo_a` (synthetic) | project tests |
| Gamry DTA | Gamry Framework | chronoamperometry, one `CURVE` table; `.` or `,` decimal | `gamry-dta-chronoa.v1` | beta | gamry-parser test files (shortened excerpts) | project tests |
| Gamry DTA | Gamry Framework | cyclic voltammetry, `CURVE1…CURVEn`; `.` or `,` decimal | `gamry-dta-cv.v1` | beta | gamry-parser `cv_data.dta` | project tests |
| Shimadzu UVProbe ASCII | UVProbe | single spectrum | none yet | planned (v0.2) | none | none |

## Gamry DTA notes

- Measured potential is `Vf` (unit row `V vs. Ref.`); measured current is `Im`.
  The applied signal `Sig` and other channels are kept as `aux__` columns.
- `CURVE TABLE <n>` declares a row count. A file with fewer rows is
  `needs_review` ("truncated file?"). The public gamry-parser chronoamperometry
  test files are such excerpts (5258 declared, 10 present).
- Templates select tables by name: `"tables": "CURVE"` converts `CURVE`,
  `CURVE1`, `CURVE2`, … and skips others such as `OCVCURVE` (reported as a
  warning).
- `seq` restarts in each table; the Gamry `Pt` column is kept as `aux__Pt`.
- A file is recognised as Gamry when its first non-blank line is `EXPLAIN`,
  with LF, CRLF or CR line endings.
- A table name that occurs twice, or a parameter repeated with a different
  value, is an issue line (`needs_review`). A row or note count that is not
  a plain number is a warning and is not used. A count of more than 640 digits
  is not read either: a warning for notes, `needs_review` for rows, since no
  file has that many.
- If the tables of a file have different columns (`OCVCURVE` and `CURVE`),
  `make-template` asks for `--tables`.
- The Gamry templates pin `TAG` (experiment type) and, where present,
  `CONVENTION` (current convention) and `IRCOMP` (IR compensation) as raw
  codes. A file recorded with a different setting is `needs_review`. The CV
  test file has no `CONVENTION`/`IRCOMP` lines, so `gamry-dta-cv.v1` pins
  only `TAG`; a template made with `make-template` from a real CV export pins
  all three.
- The `Over` column is documented by Gamry only as "a code indicating various
  kinds of error conditions"; a clean point is all dots. Any other character
  makes the file `needs_review`, with one problem per flagged line. The
  characters are reported as they are, not interpreted, and stay in
  `aux__Over`. The provenance record counts them in `flagged_points`.
- Cross-check: `tests/test_crosscheck_gamry_parser.py` compares every row and
  channel with gamry-parser (>= 1.1), an independent reader, on the public
  test files and on generated files with either decimal mark. The only
  difference is intended: gamry-parser accepts a table shorter than it
  declares, LabCSV reports it. Run with
  `python -m pip install -e ".[dev,crosscheck]"`; CI runs it in its own job.
- Status moves from **beta** to **tested** only after real, complete lab
  exports (at least 5 per export type) are checked point by point.
