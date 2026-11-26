# Synthetic scenarios

About 20 small hand-written files, each with an expected table and expected
warnings in `tests/reference/synthetic/`. Planned cases:

- negative values with `-` and `−` (U+2212)
- scientific notation with dot and comma decimal marks
- `µA` / `uA` / `μA`
- quoted field containing the delimiter
- empty cell, declared missing-value code, numeric zero
- reverse scan, repeated point (both must be kept in order)
- CRLF and LF line endings, UTF-8 BOM, cp1252
- ambiguous thousands separator (`1,234`) → needs_review
- unit row conflicts with header → needs_review
- extra column, short row
