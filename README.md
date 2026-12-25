# LabCSV

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24710853.svg)](https://doi.org/10.5281/zenodo.24710853)

**Instrument exports in, SI units out, every value traced to its source line.**

LabCSV converts text exports from laboratory instruments into one standard
table. The decisions you make on the first file (columns, units, decimal mark)
are saved as a template. Later files are converted only while they still match.
If anything changed, LabCSV stops and tells you why.

```text
$ labcsv convert examples/demo_a/run1_semicolon.csv \
      --template templates/ec-semicolon-ms-mV-mA.v1.json --out review/
converted     run1_semicolon.csv  -> run1_semicolon.csv (3 points)

$ labcsv convert changed.csv --template templates/ec-semicolon-ms-mV-mA.v1.json --out review2/
needs_review  changed.csv  template does not fit: columns missing from the file: ['I/mA'] (+1 more)
```

## Context

LabCSV comes from my work with electrochemical measurements and UV-Vis spectra,
where the small decisions made while preparing a file for analysis can change the
result. It turns that experience into software that other laboratories can use with
their own instrument exports.

## Why

A current read in mA instead of A is off by a factor of 1000. A voltammogram
sorted by potential loses its scan order. Neither mistake raises an error.
LabCSV makes these decisions explicit and refuses to repeat them silently.

## What it will not guess

- a decimal mark the file does not decide (`1,234`)
- a thousands separator
- a unit outside its unit table
- a table shorter than it declares (`CURVE TABLE 5258` with 10 rows)
- a changed setup in a Gamry file (experiment type, current convention, IR compensation)
- a point the instrument flagged as an error (Gamry `Over`, EC-Lab `error`)
- a date and time where elapsed seconds are expected (EC-Lab `time/s`)

Such files end as `needs_review`, with the reason and the source line.

## What you get

For each file:

- `run1.csv` with `time_s`, `potential_V`, `current_A`, the source line of every
  row and the original order
- `run1.provenance.json` with the source SHA-256, template version, unit factors,
  decimal mark and where each decision came from

For each run: `summary.csv`.

## Quick start

```bash
python -m pip install labcsv-trace
```

The package is called `labcsv-trace` on PyPI because an unrelated package
already uses the name `labcsv`. The command and the Python module are both
`labcsv`. Python 3.10 or later, no dependencies outside the standard library.

The example files are in the repository:

```bash
git clone https://github.com/deryahazal/labcsv.git
cd labcsv
labcsv inspect examples/demo_a/run3_tab.tsv
labcsv make-template examples/demo_a/run3_tab.tsv \
    --map time_s=t --map potential_V=E --map current_A=I --out my-export.v1.json
labcsv check examples/demo_a/run3_tab.tsv --template my-export.v1.json     # dry run, writes nothing
labcsv convert examples/demo_a/run3_tab.tsv --template my-export.v1.json --out review/
```

## From Python

```python
import labcsv

result = labcsv.convert(
    "examples/demo_a/run1_semicolon.csv", "templates/ec-semicolon-ms-mV-mA.v1.json"
)
print(result.report())  # status, points, and each problem with its source line
df = result.to_pandas()  # needs pandas: pip install "labcsv-trace[pandas]"
```

The same rules apply as on the command line. A file that is not `converted`
raises `labcsv.NotConvertedError` when its data is requested; pass
`allow_review=True` to look at it anyway. `result.rows()` gives exact decimal
values, `result.write_csv()` and `result.provenance()` give the standard CSV
and the provenance record. A worked example with plots:
[examples/quickstart.ipynb](https://github.com/deryahazal/labcsv/blob/main/examples/quickstart.ipynb).

## Supported

| Input | Scope |
|---|---|
| Generic CSV / TSV | one table; `,` `;` or tab; `.` or `,` decimal mark; optional unit row |
| Gamry Framework DTA | chronoamperometry and cyclic voltammetry; one or more `CURVE` tables |
| BioLogic EC-Lab `.mpt` | chronoamperometry and cyclic voltammetry (CV, CVA); elapsed time |

## Status

Alpha. Tested on synthetic files and public Gamry and BioLogic files, and
cross-checked row by row against independent readers (gamry-parser, ixdat);
not yet validated on complete laboratory exports. Details:
[supported exports](https://github.com/deryahazal/labcsv/blob/main/docs/supported-exports.md),
[output format](https://github.com/deryahazal/labcsv/blob/main/docs/data-contract.md),
[templates](https://github.com/deryahazal/labcsv/blob/main/docs/template-format.md),
[contributing](https://github.com/deryahazal/labcsv/blob/main/CONTRIBUTING.md).

## License

Code: MIT. Example data: CC BY 4.0. Third-party test files keep their own
licenses: MIT, CC BY 4.0 or CC0 (see `tests/fixtures/gamry_parser/NOTICE` and
`tests/fixtures/biologic/NOTICE`). How to cite:
[CITATION.cff](https://github.com/deryahazal/labcsv/blob/main/CITATION.cff), archived on Zenodo as
[doi:10.5281/zenodo.24710853](https://doi.org/10.5281/zenodo.24710853).
