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
| `labcsv_template` | must be the integer `1` (not `true`, not `1.0`) |
| `id` | 1–64 letters, digits, `-`, `_`; starts with a letter or digit |
| `version` | integer ≥ 1; the file is named `<id>.v<version>.json` |
| `profile` | `electrochemistry` (v0.1) |
| `signature.delimiter` | `","`, `";"` or `"\t"` |
| `signature.decimal` | `"."`, `","` or `null` (each file decides, or `--decimal`; a file that does not decide is `needs_review`) |
| `signature.header` | column names exactly as in the file, no duplicates |
| `signature.unit_row` | `null`, or one unit string (or `null`) per header column |
| `signature.blocks` | `"single"` or `"multiple"` |
| `signature.tables` | optional table name for files with named tables (Gamry DTA): `"CURVE"` selects `CURVE`, `CURVE1`, `CURVE2`, … but not `OCVCURVE`; omitted = every table |
| `data_start` | `"after_header"` (optional) |
| `fields` | target field → `{"source": <column>, "unit": <unit>}` |
| `conditions` | name → `{"value": <string>, "origin": "template", "from_file": <metadata key>}`; `origin` and `from_file` optional (see below) |
| `per_file_required` | values that must come from each file or `--set` (optional); a name here must not also be a condition |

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
  A reference electrode after the unit is not part of it: `E/mV vs. Ag/AgCl`
  and `E [mV vs. SCE]` name `mV`, so unit `V` is rejected.
- A name may not be both a condition and in `per_file_required`.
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

## Conditions checked against the file (`from_file`)

A condition with `from_file` names a metadata key that every later file must
repeat with the same value:

```json
"conditions": {
  "experiment_type":          {"value": "CHRONOA", "from_file": "TAG"},
  "gamry_current_convention": {"value": "1",       "from_file": "CONVENTION"},
  "gamry_ir_compensation":    {"value": "0",       "from_file": "IRCOMP"}
}
```

- Different value in the file → conflict, both values recorded, `needs_review`.
- Key missing from the file → warning; the template value is recorded as
  `origin: "template"` (not checked).
- Without `from_file`, a condition is compared with a metadata key of the same
  name, if the file has one.

`labcsv make-template` pins `TAG`, `CONVENTION` and `IRCOMP` automatically for
Gamry files (when present) and any other key given with `--pin KEY`. Gamry
values are stored as the raw codes found in the file; LabCSV does not
translate them (Gamry documents its default convention as anodic current
positive, but the meaning of each code is not documented in the file).

The reference electrode in a unit row (`V vs. Ref.`, `V vs. Ag/AgCl`) is
recorded as the condition `potential_reference` with `origin: "file"`. A
template condition of that name is checked against it.

## Other rules

- Templates contain no expressions or code.
- `conditions` hold only values that are truly constant for this layout.
  Per-measurement values (sample id, date) go in `per_file_required`.
- A changed template is saved with a new `version`; saving never overwrites an
  existing file.
