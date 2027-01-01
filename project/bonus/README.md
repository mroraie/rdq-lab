# Bonus: reproducible simulation results

This folder contains the complete ns-3 output of the Table 1 protocol run for the
built-in 11,744-byte input across all eight fault-injection scenarios. It is a
byte-identical copy of the preserved `results-state/` run: every reconstructed
file is included together with its event trace (with per-line state snapshots)
and the machine-readable `summary.json`.

## Reproduce

From the `project/` directory in Ubuntu/WSL with the ns-3 virtual environment activated:

```bash
python -B src/simulate.py --output-dir bonus
```

The built-in input is written to `original.bin`. Each `<case>.received.bin` must
be byte-for-byte identical to it.

## Results

| Case | Elapsed (ms) | Order retries | Timeout retries | Duplicates ignored | Corrupted ignored | Sender freed / retained / teardown | Byte-equal |
|---|---:|---:|---:|---:|---:|---:|---|
| `no-loss` | 23.851200 | 0 | 0 | 0 | 0 | 8 / 4 / 4 | yes |
| `data-loss` | 26.212800 | 1 | 0 | 0 | 0 | 8 / 4 / 4 | yes |
| `retransmission-loss` | 28.574400 | 2 | 0 | 0 | 0 | 0 / 12 / 12 | yes |
| `request-loss` | 24.574400 | 1 | 0 | 0 | 0 | 8 / 4 / 4 | yes |
| `tail-loss` | 87.932800 | 0 | 1 | 0 | 0 | 11 / 1 / 1 | yes |
| `duplicate-data` | 25.571200 | 0 | 0 | 1 | 0 | 8 / 4 / 4 | yes |
| `corrupt-data` | 26.212800 | 1 | 0 | 0 | 1 | 8 / 4 / 4 | yes |
| `corrupt-request` | 24.574400 | 1 | 0 | 0 | 1 | 8 / 4 / 4 | yes |

All eight received files share the SHA-256 digest of `original.bin`:
`03e390acef0286310c5c1d4935351af5037468460490a221e85b5d4c83a0e201`.

The sender columns show chunks freed by SNACK-carried cumulative `RCV.ACK` before
completion, chunks still retained at receiver completion, and chunks released at
teardown. They are sender-side counts, separate from the receiver's delivery
state: because there is no independent final ACK, the tail can remain buffered
until teardown, and a persistent gap can prevent any cumulative release.

## Files

- `original.bin` — built-in generated input.
- `summary.json` — full per-case metrics, drops, retry counts, ACK-driven sender reclamation, RTO/SRTT, header size, and SHA-256.
- `<case>.received.bin` — reconstructed file for each case.
- `<case>.trace` — timestamped protocol and fault event trace with JSON receiver/sender snapshots.
