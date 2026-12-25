# Supported exports

Status values: **tested** (real exports from a lab, with independently checked
points), **beta** (documented format and public samples only), **planned**.

| Format | Instrument / software | Export settings | Templates | Status | Samples | Tested by |
|---|---|---|---|---|---|---|
| Generic CSV/TSV | any | one table; `,` `;` or tab; `.` or `,` decimal; optional unit row | `ec-*` in `templates/` | beta | `examples/demo_a` (synthetic) | project tests |
| Gamry DTA | Gamry Framework | chronoamperometry, one `CURVE` table; `.` or `,` decimal | `gamry-dta-chronoa.v1` | beta | gamry-parser test files (shortened excerpts) | project tests |
| Gamry DTA | Gamry Framework | cyclic voltammetry, `CURVE1…CURVEn`; `.` or `,` decimal | `gamry-dta-cv.v1` | beta | gamry-parser `cv_data.dta` | project tests |
| BioLogic `.mpt` | EC-Lab, text export | chronoamperometry; elapsed time; `.` or `,` decimal | `biologic-mpt-ca.v1` or your own | beta | ixdat and galvani test data | project tests |
| BioLogic `.mpt` | EC-Lab, text export | cyclic voltammetry (CV, CVA); elapsed time; `.` or `,` decimal | `biologic-mpt-cv.v1` or your own | beta | ixdat test data | project tests |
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
  `make-template` asks for `--tables`. If selected tables (`CURVE1`, `CURVE2`)
  differ in columns or units, the file is `needs_review`; tables that differ
  from the first one are not converted, and the problem gives the number of
  their rows.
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

## BioLogic EC-Lab `.mpt` notes

The rules below come from the EC-Lab manuals (v10.38, 2014) and from about 90
public files written by software versions 10.19 to 11.62. What neither of them
settles is listed under "Not known".

**Make your own template.** The columns of an `.mpt` file depend on the software
version, the technique and the choices in the export dialog, and a template
records the exact set of columns. The two templates in `templates/` fit exports
with the same columns as the files they were made from (EC-Lab 11.27 for
`biologic-mpt-ca.v1`, 11.43 for `biologic-mpt-cv.v1`). For other exports one
command is enough:

```bash
labcsv make-template my_run_CA_C01.mpt --out my-ca.v1.json
```

It maps `time/s`, `Ewe/V` and the current column (`I/mA` or `<I>/mA`) and pins
the technique. If the file has both currents, it asks for `--map`.

What is read:

- A file is recognised by its first line, `EC-Lab ASCII FILE` or
  `BT-Lab ASCII FILE`. Line 2 (`Nb header lines : N`) says that line N is the
  column header. LabCSV uses this line and checks it: if it is blank, holds
  numbers or has no usable column names, or if the file is shorter, the file is
  `unsupported` with the reason. The header is not searched for elsewhere.
- One extra tab at the end of the column header is normal and ignored. A data
  row with more or fewer fields than the header is an issue line
  (`needs_review`).
- `Nb header lines : 3` means an export without preamble. It converts, but the
  file then does not say which technique it is; a pinned technique gives the
  warning "not checked".
- Potential is `Ewe/V`, the measured potential. `control/V` is the potential that
  was set. It is never used in place of `Ewe/V` and stays in `aux__control/V`.
- Current is `I/mA` (instantaneous) or `<I>/mA` (averaged over a time or
  potential step). The template records which one it is.
- `time/s` counts from the start of the acquisition, not of the technique, so a
  file from a linked sequence can start at any value.
- `Ns` is the number of the potential step in chronoamperometry. `cycle number`
  counts cycles in cyclic voltammetry, but in chronoamperometry it follows the
  sign of the current. LabCSV keeps both as `aux__` columns and does not
  interpret them. The same holds for `ox/red`, which is not a reliable sign of
  the current.

What needs attention:

- **Absolute time.** With one export option, the column `time/s` holds a date and
  time (`11/20/2024 11:38:41.707`) under the same name. It is never converted:
  the file is `needs_review` with one problem that names the first line and the
  number of cells. Export the file again with elapsed time.
- **`error` is not 0.** The file is `needs_review`, with one problem per flagged
  line, as for Gamry `Over`; the lines are counted in `flagged_points`. The manual
  calls `error` an error bit and says nothing more, so LabCSV does not interpret
  it. Of 29 flagged rows in 25 public CA, CV and CVA files, 14 (from 3 files)
  hold a current of 2.5 times the `I Range` given in the preamble; one CVA file has
  the same value, -0.25009 mA with a range of 100 µA, on 9 rows. Look at the lines
  named in the problems. If you accept them,
  `labcsv.convert(...).rows(allow_review=True)` gives the data, with the flag in
  `aux__error`. **A missing flag does not prove a good reading.** The manual
  (v10.38) gives 2.4 times the `I Range` as the maximum measurable current, and
  public files contain rows above this limit without the flag. LabCSV does not
  check the current against the range.
- **Truncated files.** If the file has a loop block (`Loop 3 from point number 60
  to 79`), its last point gives the number of rows and a shorter file is
  `needs_review`. A cut inside a row shows in the number of its fields. A cut
  inside the last field shows only if every row above writes that column in one
  form, such as `2.502283725973355E-001`, which most exports do; the line is then
  an issue. Two cases cannot be recognised: a file without a loop block that was
  cut at a line end, and, with or without a loop block, a cut inside the last
  field when the numbers of that column vary in length (`0,000974524359`) or the
  file has a single row.
- **No data rows.** Such a file is `needs_review`, never `converted`.
- **`Modify on` blocks** list parameters that were changed during the run. The
  file is converted with a warning, since the parameters listed first do not apply
  to every point.
- **Reference electrode.** The line `Reference electrode` is kept as metadata and
  is not used as the reference of the potential. Most files do not have it, and
  where it is present it may be an unchanged setting.
- **`XXX`** stands for a value that is not available. In a mapped column it makes
  the file `needs_review` unless the template declares it (`--missing XXX`).
- **Metadata keys** follow the file, with additions where a name can occur more
  than once: `Technique` (line 4), `Saved on / File` (indented lines),
  `Ei (V) vs.`, `Comments #2`, `Modify on #2 / E1 (V)`. The values of several
  sequences are joined with ` | `.

Not supported:

- Exports without the first line `EC-Lab ASCII FILE`, which start with the column
  header. Nothing in them says where they come from, and the rules above are not
  applied. The generic reader opens them. The extra tab usually hides the header
  from it, so a template with these column names does not fit and the file is not
  converted. An export without that tab is read like any table with a header.
- `.mpr` files (binary).
- Techniques other than CA, CV and CVA. The reader opens them, since the layout is
  the same, but their columns and options have not been examined one by one.

Not known:

- the meaning of `error` beyond its name;
- whether the option for the inverted sign convention of the current changes the
  exported values; no line in the files records it (the manual gives positive
  current for oxidation as the default);
- whether other language versions of EC-Lab write other texts, and which encoding
  PCs outside the western code page use (a file with characters other than
  `µ`, `²`, `³` and `°` gives a warning when it is read as cp1252);
- whether a CA or CV file exported one file per loop keeps a loop block that does
  not match its rows; it would be `needs_review`.

Cross-check: `tests/test_crosscheck_ixdat.py` compares every row and column with
ixdat (>= 0.5), an independent reader, on the public test files and on generated
files with either decimal mark. The differences are intended: ixdat reads a text
such as `XXX` as 0, does not look at `error`, and does not compare the loop block
with the number of rows. The public files in the repository are two CA files and
one CV file with a single cycle. CVA and several cycles are tested there with
generated files only. On 2026-12-25 the same comparison was run once on 26 public
CA, CV and CVA files (139325 rows, 6 of the files CVA) that are not all in the
repository: every row and column agreed.

Status moves from **beta** to **tested** under the same rule as for Gamry files.
