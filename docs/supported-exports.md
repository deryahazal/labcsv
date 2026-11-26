# Supported exports

Status values: **tested** (real exports from a lab, with independently checked
points), **beta** (documented format and public samples only), **planned**.

| Format | Instrument / software | Export settings | Templates | Status | Samples | Tested by |
|---|---|---|---|---|---|---|
| Generic CSV/TSV | any | one table; `,` `;` or tab; `.` or `,` decimal; optional unit row | `ec-*` in `templates/` | beta | `examples/demo_a` (synthetic) | project tests |
| Gamry DTA | Gamry Framework | chronoamperometry, one `CURVE` table; `.` or `,` decimal | `gamry-dta-chronoa.v1` | beta | gamry-parser test files (shortened excerpts) | project tests |
| Gamry DTA | Gamry Framework | cyclic voltammetry, `CURVE1…CURVEn`; `.` or `,` decimal | `gamry-dta-cv.v1` | beta | gamry-parser `cv_data.dta` | project tests |
| Shimadzu UVProbe ASCII | UVProbe | single spectrum | — | planned (v0.2) | — | — |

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
- Status moves from **beta** to **tested** only after real, complete lab
  exports (at least 5 per export type) are checked point by point.
