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
| `missing_values` | list of exact cell texts that stand for a missing value, e.g. `["NaN", "-999"]` (optional, see below) |

Unknown keys anywhere are rejected. All problems are reported at once.

`missing_values` was added after version 0.1.2. The format is still
`labcsv_template: 1`, and a template without the key works as before. LabCSV
0.1.2 and older reject a template that has it (`unknown key
'missing_values'`), so an old version never reads a code as a value by
accident. `make-template` writes the key only when codes are given.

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

## Missing-value codes (`missing_values`)

Some instruments write a code such as `NaN` or `-999` where they have no
value. Without a declaration, `NaN` is not a number (`needs_review`) and `-999`
is read as the number it is. A template can declare such codes:

```json
"missing_values": ["NaN", "-999"]
```

```bash
labcsv make-template run.csv --map ... --missing=NaN --missing=-999 --out t.v1.json
```

Write `--missing=CODE` with the equals sign when the code starts with `-`.

- **Exact text.** A cell matches when its text, without surrounding
  whitespace, is the same as a code, character by character. Case counts.
  Numbers are not compared: `-999` does not match `-999.0`, which is then read
  as the number -999.0. If a file uses several spellings, declare each one.
- **Mapped columns only.** The codes apply to the columns in `fields`, in the
  tables the template selects. `aux__` columns keep the source text.
- **Result.** A matched cell is empty in the output, never `0`. The provenance
  record counts it under `missing_codes`, apart from empty cells.
- **Decimal mark.** Matched cells are left out when the decimal mark of the
  file is decided: `-999,0` neither contradicts a file that writes `0.5` nor
  decides the mark of a file whose own values leave it open. The same text in
  an unmapped column is an ordinary cell and still counts. One case is a problem
  (`needs_review`): every converted value with a separator could also have it for
  thousands (`1.234`), and a matched code is written with the other mark
  (`-999,0`). The code may then be the only sign that the values are wrong by a
  factor of 1000. The same rule holds for numbers in columns that are not
  converted; see [data-contract.md](data-contract.md).
- **Codes that are numbers.** They are allowed, because `-999` is one, but the
  template applies them to every mapped column and cannot tell a code from a
  reading with the same text (-999 mV is a possible potential). Declare a
  number only if the instrument cannot report it as a reading. Each use is a
  warning that names the column and the number of cells. This includes numbers
  with thousands separators, such as `9,999.99`.
- **Zero is rejected** in any spelling (`0`, `0.0`, `-0,00`, `0E+0`). It is an
  ordinary reading, such as the first time point or no current, so as a code it
  would remove real values from nearly every file.
- **Also rejected:** an empty string (an empty cell is always missing), a code
  with surrounding whitespace (it could never match), a code listed twice, and
  anything that is not a string.

The codes are not used to find the table: a cell with a code counts there like
any other cell. Its text also takes part in finding the delimiter. In a short
file with few numeric rows, the comma of `-999,0` can make `,` look like the
delimiter; the template then does not fit (`needs_review`). A data row needs at least one number,
and at least half of its filled cells must be numbers or tokens the reader knows
(`NaN`, `n/a`, `-`, `inf` and similar, see [data-contract.md](data-contract.md)).
If the first data row of a generic file is not such a row, for example
`NaN;NaN;NaN` or `0.5;OVLD;OVLD`, it looks like a header. The file is then not
converted: the template does not fit, or no table is found.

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
Gamry files and `Technique` for EC-Lab files (when present), and any other key
given with `--pin KEY`. Gamry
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
