# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

The tool was developed intermittently over an extended period before its first
public release; the public history of this repository begins with the code
prepared for that release.

## [Unreleased]

### Added
- Published on PyPI as `labcsv-trace` (the name `labcsv` belongs to an unrelated
  package). The command and the Python module are still `labcsv`.
- Release workflow: a published GitHub release builds the wheel and sdist, tests
  the installed wheel and uploads both to PyPI through trusted publishing.
- `py.typed` marker, so type checkers use the package's annotations.
- Python interface: `labcsv.convert(path, template)` returns a `Result` with
  `status`, `problems`, `rows()` (exact decimals), `to_pandas()`, `write_csv()`
  and `provenance()`. The data of a file that is not `converted` is given only
  with `allow_review=True`; otherwise `NotConvertedError` is raised. Optional
  extra `labcsv-trace[pandas]`.
- `examples/quickstart.ipynb`: the Python interface on the demo files and a
  Gamry voltammogram, including an incomplete file and template drift. A test
  runs it and checks that its saved outputs are current.
- Missing-value codes: a template can list exact cell texts such as `NaN` or
  `-999` under the optional key `missing_values` (`make-template --missing CODE`).
  A matched cell in a mapped column is empty in the output, never `0`. The
  provenance record counts it under the new key `missing_codes`, by code and
  field; `missing_cells` still counts only empty source cells. Codes do not
  take part in decimal mark detection. Zero is not accepted as a code, and each
  use of a code that could be a reading gives a warning. Templates without the key
  work as before; version 0.1.2 and older reject templates that have it.
- BioLogic EC-Lab text exports (`.mpt`) for chronoamperometry and cyclic
  voltammetry (CV, CVA), status beta. The column header is taken from line 2 and
  checked, the loop block gives the declared number of rows, and parameters keep
  their line numbers. A date and time in `time/s` is never converted. A point
  whose column `error` is not 0 makes the file `needs_review`, like Gamry `Over`,
  and is counted in `flagged_points`. A last field that was cut off is recognised
  where the rows above have one number format.
- `make-template` maps `time/s`, `Ewe/V` and the current column of EC-Lab files,
  asks if there are two current columns, and pins the technique. Templates
  `biologic-mpt-ca.v1` and `biologic-mpt-cv.v1`; a template records the exact
  columns, so most exports need their own.
- Public `.mpt` files as test data (MIT, CC BY 4.0, CC0; see NOTICE) and a
  cross-check of every row and column against ixdat in the extra `crosscheck`.

### Changed
- `--redact` masks user, file, folder, host, address, device, channel, setting
  file and comments of EC-Lab files. For every format, a masked value is now also
  masked where it occurs in other metadata and conditions, and so are absolute
  paths. The limits are in docs/data-contract.md.
- A file whose selected tables have no data rows is `needs_review`; it used to be
  converted to an empty table. `inspect` reports it too.
- Date and time text in a time column is one problem for the column instead of
  one per row.
- Package metadata: classifiers, project links (documentation, changelog,
  issues, DOI) and an explicit sdist file list.
- README: install from PyPI; links work on the PyPI page.
- CI builds the package and checks its metadata with `twine check --strict`.
- CI measures branch coverage and requires at least 90 %. Dependabot keeps the
  GitHub Actions current; an optional pre-commit configuration runs ruff.
- Reading large files is faster. Format detection recognises a number with one
  pattern match instead of building its value, and splits unquoted lines
  directly. Every row is still examined, and the detected format, the
  ambiguities and the results are the same as before.
- A value at or beyond the limits of a float64 column (for example `1E400`, which
  would become infinity) now makes the file `needs_review`; it used to be written as it was.
- A file is `needs_review` when its converted values could be wrong by a factor
  of 1000: every value with a separator is like `1.234`, and a numeric column
  that is not converted clearly uses the other decimal mark (`0,5`). It used to
  be converted with the mark of the template or `--decimal`.
- `labcsv convert` shows how many warnings a converted file has, and a last line
  says where to read them. Exit codes and `summary.csv` are unchanged.

### Fixed
- A cell with an extreme exponent such as `1E9999999999999999999` is a problem
  with its line and column (`needs_review`). It used to stop the whole file with
  the state `error`, and `labcsv.convert` raised an exception.
- Gamry files: a count too long to read (more than 640 digits) no longer gives
  the state `error`. A declared row count of that length is a problem
  (`needs_review`), a note count a warning.
- A selected table whose columns or units differ from the first one is not
  converted, and the problem gives the number of its rows (`needs_review`). Such
  a file ended as `error` if a mapped column was missing. Otherwise
  `Result.rows(allow_review=True)` could fail, leave out a column, or give values
  read with the unit of the first table.

## [0.1.2] - 2026-12-01

### Changed
- README: a short Context section on the research that led to the tool.

## [0.1.1] - 2026-12-01

### Changed
- CITATION.cff lists only the concept DOI, which always resolves to the latest archived version.
- The changelog describes how the tool was developed before its first public release.

## [0.1.0] - 2026-12-01

First release (alpha).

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

### Fixed
- A column name with a reference electrode (`E/mV vs. SCE`, `E/mV vs. Ag/AgCl`,
  `E vs. SCE [mV]`, `E vs. SCE / mV`) is checked against the field unit; before, unit `V` was accepted and values
  came out 1000 times too large.
- A file whose decimal mark nobody decides (mixed `1.5` and `2,5`, or only
  `1,234`-like values) is `needs_review`; cells are no longer read each with
  its own mark.
- Output names never collide (`a.csv`, `a.tsv`, `a.csv.txt`, a source named
  `Summary`): a taken name gets `~2`, `~3`, ...; an error record never
  replaces another file's record. Sources are sorted the same way on every
  platform.
- `--redact` also masks conditions, conflicts, problems, warnings, error
  records and `summary.csv`. Paths are masked whole, also with spaces; line
  numbers, column names and numbers in messages stay readable.
- Generic metadata lines split at the first separator: `File;C:\data\run.csv`
  and `Start time;10:30:00` keep their keys.
- A repeated Gamry table name, and a metadata key repeated with a different
  value, are issue lines (`needs_review`) instead of warnings. Note: a file
  with lines such as `Channel;1;...` and `Channel;2;...` now needs review,
  because both lines use the key `Channel`.
- Labelled numeric rows above the header (`Potential window,-0.5,0.5`) are
  metadata, with a warning per row; this applies only when no header sits
  above them and the rows under the real header are not labelled, so a
  `Sample` column or a repeated header never hides data rows; a first data row with `NaN` or `-` is no longer taken as the
  header; unit rows such as `mV vs. Ag/AgCl` and `mA/cm2` are recognised (a
  reference only after a potential unit, so `A vs B` is not a unit row);
  `NaN` cells no longer block decimal-mark detection.
- Gamry files are recognised with CR line endings or a leading blank line;
  decimal-mark detection compares columns within each table (`OCVCURVE`);
  a row or note count such as a superscript digit no longer crashes the reader.
- A template condition no longer satisfies `per_file_required`; a template
  that lists a name in both is rejected. `"labcsv_template": true` or `1.0`
  is rejected.
- `convert` with `--out` below a file exits with code 2 and a message.
- Line counts compare against the number of source lines, so a skipped line
  is caught. CSV errors other than broken quotes are named.
- `make-template` asks for `--tables` when tables have different columns.
- Docs: exit codes in `--help`, `decimal: null` in the template format. The
  version is written once (`__init__.py`); a test keeps `CITATION.cff` in
  step. The new-export issue template uses an existing label.
