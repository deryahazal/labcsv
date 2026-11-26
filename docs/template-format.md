# Template format (`labcsv_template: 1`)

A template is a JSON file that records the decisions made on a first file so
they can be reused on later files with the same export layout.

```json
{
  "labcsv_template": 1,
  "id": "ec-semicolon-ms-mV-mA",
  "version": 1,
  "profile": "electrochemistry",
  "signature": {
    "delimiter": ";",
    "decimal": ",",
    "header": ["t/ms", "E/mV", "I/mA"],
    "unit_row": null,
    "blocks": "single"
  },
  "data_start": "after_header",
  "fields": {
    "time_s":      {"source": "t/ms", "unit": "ms"},
    "potential_V": {"source": "E/mV", "unit": "mV"},
    "current_A":   {"source": "I/mA", "unit": "mA"}
  },
  "conditions": {
    "reference_electrode": {"value": "Ag/AgCl (3 M KCl)", "origin": "template"},
    "current_sign_convention": {"value": "anodic_positive", "origin": "template"}
  },
  "per_file_required": ["sample_id"]
}
```

## Keys

| Key | Rule |
|---|---|
| `labcsv_template` | must be `1` |
| `id` | 1–64 letters, digits, `-`, `_`; starts with a letter or digit |
| `version` | integer ≥ 1; the file is named `<id>.v<version>.json` |
| `profile` | `electrochemistry` (v0.1) |
| `signature.delimiter` | `","`, `";"` or `"\t"` |
| `signature.decimal` | `"."`, `","` or `null` (integers only) |
| `signature.header` | column names exactly as in the file, no duplicates |
| `signature.unit_row` | `null`, or one unit string (or `null`) per header column |
| `signature.blocks` | `"single"` or `"multiple"` |
| `signature.tables` | optional table name for files with named tables (Gamry DTA): `"CURVE"` selects `CURVE`, `CURVE1`, `CURVE2`, … but not `OCVCURVE`; omitted = every table |
| `data_start` | `"after_header"` (optional) |
| `fields` | target field → `{"source": <column>, "unit": <unit>}` |
| `conditions` | name → `{"value": <string>, "origin": "template"}` (optional) |
| `per_file_required` | values that must come from each file or `--set` (optional) |

Unknown keys anywhere are rejected. All problems are reported at once.

## Fields of the `electrochemistry` profile

| Field | Quantity | Units allowed | Required |
|---|---|---|---|
| `time_s` | time | s, ms, µs, min, h | no |
| `potential_V` | potential | V, mV, µV | yes |
| `current_A` | current | A, mA, µA, nA, pA | yes |

The micro prefix may be written `µ` (U+00B5), `μ` (U+03BC) or `u`; it is saved
as `µ`. Units come only from `src/labcsv/units.py`; a template cannot define one.
Conversions are exact (`Decimal`); a conversion that would need rounding fails.

## Consistency rules (checked when loading)

- Every `source` must be a column in `signature.header`.
- A column may be mapped to only one field.
- If a column name carries a known unit (`t/ms`, `I [mA]`, `I (mA)`,
  `I in mA`), the field unit must be the same. `I/mA` with unit `A` is rejected.
- If `unit_row` gives a unit for a mapped column, the field unit must match it.
  A reference electrode in the unit row (`V vs. Ref.`) is not part of the unit.

## Drift: when a template does not apply

`compare_signature` lists every difference between the template and a file.
Any difference moves the file to `needs_review`; old factors are never applied.

| Drift key | Example |
|---|---|
| `delimiter` | template `;`, file `,` |
| `decimal` | template `,`, file `.` (a file whose decimal mark is undecided is **not** drift: the template decides it) |
| `header.missing` / `header.unexpected` | `I/mA` became `I/A`; a new column appeared |
| `unit_row` | unit row present in one, absent in the other |
| `unit_row.<column>` | `µA` became `mA`; `V vs. Ag/AgCl` became `V vs. SCE` |
| `blocks` | single table became several |

Column order alone is **not** drift: columns are matched by name.

## Other rules

- Templates contain no expressions or code.
- `conditions` hold only values that are truly constant for this layout.
  Per-measurement values (sample id, date) go in `per_file_required`.
- A changed template is saved with a new `version`; saving never overwrites an
  existing file.
