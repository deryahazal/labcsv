# Contributing to LabCSV

## Development setup

```bash
python -m pip install -e ".[dev]"            # add ,crosscheck to run the gamry-parser cross-check
ruff check . && ruff format --check . && mypy && python -m pytest
```

## Ground rules

- **Expected values are written independently of LabCSV.** Never copy LabCSV
  output into `tests/reference/`. Compute expected values by hand, in a
  spreadsheet, or with the instrument software.
- **Source order is never changed.** A reverse scan or a repeated point is valid data.
- **No silent conversions.** If a unit, header or block pattern differs from the
  template, the file must end in `needs_review`.
- **Templates are data.** They cannot contain expressions or code, and they
  cannot define new units; units come only from `src/labcsv/units.py`.
- **Fixtures keep their bytes.** Line endings and encodings in `tests/fixtures/`
  are part of the test (see `.gitattributes`).

## Adding an export format (template)

Open a *New export format* issue first. A template PR contains:

1. A sample file with personal data removed (operator name, local paths,
   instrument serial numbers) and a stated license.
2. Three checked points (first, middle, an extreme value): source line number,
   raw text and expected SI values.
3. Expected row and block counts.
4. A counterexample the template must reject.
5. A row in `docs/supported-exports.md`: instrument, software version, export
   settings, tested by whom.

A reviewer checks the physical meaning of each column and every conversion factor.
