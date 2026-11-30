# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- Repository skeleton, packaging, CI, data contract.
- Shared reader data model (`readers/base.py`): readers keep every cell as raw
  text tied to its source line; no conversion happens inside readers.
- `count_lines()` for line accounting.
- `parse_number()` (#5): exact `Decimal` results, U+2212 minus sign,
  scientific notation with either decimal mark, `AmbiguousNumber` with both
  readings for values like `1,234`, thousands separators never removed.
- Property-based tests (Hypothesis): a parsed cell equals the written number or
  the parser raises; it never returns a different number.
- Format detection (#6): BOM / UTF-8 / cp1252 / latin-1 decoding with
  warnings, CR/LF/CRLF/mixed line endings, comma/semicolon/tab delimiter with
  CSV quoting, header and unit row, decimal mark. Undecidable settings are
  reported as ambiguities instead of guessed.
- Generic CSV/TSV reader with complete line accounting (#7): every line is
  header, meta, blank, data or issue; preamble `key: value` metadata is kept
  with its line number.
- `labcsv inspect FILE`: human-readable detection report; exit code 1 when
  anything needs review.
- Unit table (#8): exact `Decimal` factors for time, potential and current;
  µ/μ/u spellings; units inside column names (`t/ms`, `I [mA]`); reference
  electrode split from `V vs. Ref.`; conversions never round.
- Template schema (#9): strict loading that rejects unknown keys and units and
  templates that contradict themselves (`I/mA` declared as `A`); every
  problem reported at once; `save_template` never overwrites a version.
- Signature drift (#10): delimiter, decimal mark, missing or unexpected
  columns, unit row changes (including the reference electrode) and block
  pattern. Column order alone is not drift.
- Conversion engine (`convert_parsed`): template drift, issue lines,
  unparseable or ambiguous cells, missing per-file values and file metadata
  that contradicts the template or the user all lead to `needs_review`; a
  file without a table is `unsupported`. Empty cells stay missing (never
  zero), source order is kept, unmapped columns are kept as raw `aux__` text.
  The decimal mark used and where it came from (template, file, user) are
  recorded.
- `write_standard_csv`: UTF-8, `,`, `.`, LF; refuses files that are not
  `converted` and never overwrites.
- Templates for the other two Demo A spellings; the three runs convert to
  identical values. `tests/test_demo_a.py` checks them against the hand-made
  answer key (values and trapezoidal charge) once it exists.
- Gamry DTA reader (#11, #12): parameter and note lines as metadata with
  line numbers, named tables (`CURVE`, `CURVE1…n`, `OCVCURVE`) with header,
  unit row and declared row count, dot or comma decimal, complete line
  accounting. Reader selection: Gamry files are recognised by `EXPLAIN`.
- Templates can select tables by name (`signature.tables`); unselected
  tables are reported. Selected tables must share columns and units.
- A table with fewer rows than declared is `needs_review` (truncated file).
- Templates `gamry-dta-chronoa.v1` and `gamry-dta-cv.v1`; Demo B tests on the
  gamry-parser test files (MIT, copied byte-for-byte with NOTICE).
- `labcsv inspect` uses reader selection and shows tables, declared rows and
  truncation.
- Provenance record per file (#13): source and output SHA-256, reader,
  template version, decimal mark and origin, unit factors, conditions and
  conflicts, metadata with line numbers, line and table counts, drift,
  problems, warnings. Identical between runs except `created_utc`.
  `--redact` masks operator names, serial numbers and absolute paths.
- Batch conversion (#14): file or folder input, new-or-empty output folder,
  staging area, relative folder structure kept, output name collisions
  avoided, one crashing file never stops the others, `summary.csv`.
- `labcsv convert` and `labcsv make-template` (#15). `make-template` takes
  units from the unit row or the column name (or `--unit`), maps Gamry
  `T`/`Vf`/`Im` by default, validates the template, never overwrites, and
  checks it on the source file right away.
- Conditions checked against the file: template conditions may name a
  metadata key with `from_file`; a different value is a conflict
  (`needs_review`), a missing key is a warning. `make-template` pins Gamry
  `TAG`, `CONVENTION` and `IRCOMP` (raw codes) and any `--pin KEY`. The
  reference electrode from the unit row is recorded as
  `potential_reference`. The repo's Gamry templates pin these keys.
- Gamry `Over` flags: a point whose `Over` field is not all dots is a
  problem (`needs_review`); the raw flag is reported, not interpreted, and
  counted as `flagged_points` in the provenance record.
- `labcsv check PATH --template T`: dry run over a file or folder that shows
  each file's status, problems with line numbers and warnings, and writes
  nothing. Same exit codes as `convert`.
- Cross-check against gamry-parser (optional extra `crosscheck`, own CI
  job): table and row counts, order, T, Vf, Im, auxiliary channels and Over
  flags agree on the public test files and on generated DTA files with dot
  or comma decimal marks.
- Hypothesis profiles: no per-example deadline; `HYPOTHESIS_PROFILE=ci` runs
  500 examples per property in CI.
