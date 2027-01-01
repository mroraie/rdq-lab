# Bonus: reproducible simulation results

This folder contains the complete ns-3 output for the built-in 11,744-byte input
across all eight fault-injection scenarios. It is kept separately as extra-credit
evidence: every reconstructed file is included together with its event trace and
the machine-readable `summary.json`.

## Reproduce

From the project root in Ubuntu/WSL with the ns-3 virtual environment activated:

```bash
python -B src/simulate.py --output-dir bonus
```

The built-in input is written to `original.bin`. Each `<case>.received.bin` must
be byte-for-byte identical to it.

## Results

| Case | Elapsed (ms) | Order retries | Timeout retries | Duplicates ignored | Corrupted ignored | Byte-equal |
|---|---:|---:|---:|---:|---:|---|
| `no-loss` | 23.684800 | 0 | 0 | 0 | 0 | yes |
| `data-loss` | 26.046400 | 1 | 0 | 0 | 0 | yes |
| `retransmission-loss` | 28.408000 | 2 | 0 | 0 | 0 | yes |
| `request-loss` | 24.408000 | 1 | 0 | 0 | 0 | yes |
| `tail-loss` | 87.753600 | 0 | 1 | 0 | 0 | yes |
| `duplicate-data` | 25.392000 | 0 | 0 | 1 | 0 | yes |
| `corrupt-data` | 26.046400 | 1 | 0 | 0 | 1 | yes |
| `corrupt-request` | 24.408000 | 1 | 0 | 0 | 1 | yes |

All eight received files share the SHA-256 digest of `original.bin`:
`03e390acef0286310c5c1d4935351af5037468460490a221e85b5d4c83a0e201`.

## Files

- `original.bin` — built-in generated input.
- `summary.json` — full per-case metrics, drops, retry counts and SHA-256.
- `<case>.received.bin` — reconstructed file for each case.
- `<case>.trace` — timestamped protocol and fault event trace.
