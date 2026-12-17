# Demo run summary

Records read: 6.

| Run | Arm | Outcome | Halt type | Wall seconds | Tokens in | Tokens out | Cost (USD) | Verification result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bare-1 | bare | error | environment_error | - | 6152568 | 6442 | 0.0 | skipped |
| bare-2 | bare | unknown | completed | - | 12502398 | 52599 | 0.0 | skipped |
| bare-3 | bare | error | environment_error | - | 3967757 | 9381 | 0.0 | skipped |
| governed-1 | governed | error | environment_error | - | 6748737 | 9083 | 0.0 | skipped |
| governed-2 | governed | error | environment_error | - | 3446841 | 7079 | 0.0 | skipped |
| governed-3 | governed | blocked | blocker | - | 1918059 | 7569 | 0.0 | skipped |

## Outcome counts by arm

- bare: error: 2, unknown: 1
- governed: blocked: 1, error: 2

## Notes

Values absent from a record show as '-'.
The records do not say which machine served a run, so timings of different runs may come from different machines.
