# Contributing to LabCSV

## Development setup

```bash
python -m pip install -e ".[dev]"            # add ,crosscheck to run the gamry-parser cross-check
ruff check . && ruff format --check . && mypy && python -m pytest
python -m pytest --cov                       # with branch coverage; CI requires 90 %
```

Optional: `python -m pip install pre-commit && pre-commit install` runs the
ruff checks before each commit.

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

## Releasing

The package is published on PyPI as `labcsv-trace`.

1. Set the new version in `src/labcsv/__init__.py` and in `CITATION.cff`
   (`version` and `date-released`).
2. Move the `[Unreleased]` entries in `CHANGELOG.md` under the new version.
3. Commit, push, and wait for CI to pass.
4. Publish a GitHub release with the tag `vX.Y.Z` (it must match the version).
   The release workflow builds the package, tests the installed wheel and
   uploads it to PyPI; Zenodo archives the release.

To try the upload first, run the release workflow by hand from the Actions tab;
that sends the build to TestPyPI instead of PyPI.
