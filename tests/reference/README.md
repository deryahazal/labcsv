# Reference answers

Files here are expected outputs written **independently of LabCSV**: by hand,
in a spreadsheet, or from the instrument software. Never copy LabCSV output here.

## To do (issue #4): Demo A answer key

Prepare both files by hand from the three points of the synthetic CV segment.

`demo_a.csv` (UTF-8, comma-separated, dot decimal, SI units, `seq` starts at 0):

```text
seq,time_s,potential_V,current_A
0,<s>,<V>,<A>
1,<s>,<V>,<A>
2,<s>,<V>,<A>
```

`demo_a_checks.json`: the number of points and the trapezoidal integral of
current over time, in coulombs, **as a string** so it stays exact:

```json
{"charge_C": "<hand-computed value>", "points": 3}
```

Values are compared as exact decimals, so `0.5` and `0.500` are equal.

`tests/test_demo_a.py` is skipped until both files exist. It then converts all
three Demo A files with their templates and checks every value and the charge.
