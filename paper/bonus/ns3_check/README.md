# Independent ns-3 cross-check of RDQ paper section 6.2

This directory contains an independent ns-3.44 run of the three RDQ section
6.2 scenarios: `no-loss`, `data-loss`, and `retransmission-loss`.

## Method

`run_check.py` copies only the Python sources and `config.json` from
`project/src` into an isolated temporary directory. It then edits the copy,
never the repository, to use:

- MSS/chunk size 2048 bytes, window 4, three scenarios with 122,880-byte demo
  input (60 chunks)
- point-to-point link: 10 Mb/s, 30 ms one-way delay, MTU 3000 bytes
- RTO: initial 1000 ms, 60 ms floor, 1000 ms cap, 1 ms granularity (same as
  `paper/bonus/rdq/simulator.py`)
- scripted drops: `(DATA, seq=0, attempt=1)` for `data-loss`, plus
  `(DATA, seq=0, attempt=2)` for `retransmission-loss`

The copied channel wrapper adds a 3-byte pad to every UDP payload and removes
it before decoding. The RDQ header is 21 bytes and UDP adds 8 bytes, so the
padded transport overhead is 32 bytes (3 + 8 + 21), matching the paper model;
with 20 B IPv4 and 2 B PPP the wire overhead is 54 bytes. Without that pad the
transport overhead would be 29 bytes.

## Command

Run from the workspace root with the lab virtualenv and CPU pinning:

```bash
taskset -c 0,1 rdq-lab/.venv/bin/python -B rdq-lab/paper/bonus/ns3_check/run_check.py
```

`cppyy` symbol-materialization warnings from the ns-3 Python bindings are
harmless.

## Outputs

- `results.csv` — one row per scenario with all seq=0 DATA attempt send times,
  every loss-to-next-send delta, and comparisons with `paper/bonus/rdq/raw.csv`
  and Table 2
- `runs/<scenario>/<scenario>.trace` — ns-3 event trace
- `runs/<scenario>/<scenario>.received.bin` — received 122,880 bytes

## Results

All three runs completed, delivered 122,880 bytes with byte equality, used 60
chunks, and matched the expected DATA drop counts (0, 1, 2). No timeouts
occurred. Trace times are relative to the simulation start.

| Scenario | seq=0 sends (ms) | All send-to-next-send deltas (ms) | Compared delta (ms) | rdq/raw.csv (ms) | Table 2 (ms) |
|---|---|---|---|---|---:|---:|
| no-loss | 1 @ 30.043200 | none | — | blank | — |
| data-loss | 1 @ 30.043200; 2 @ 96.812800 | 1→2 = 66.769600 | 1→2 = 66.769600 | 66.769600 | 66 |
| retransmission-loss | 1 @ 30.043200; 2 @ 96.812800; 3 @ 160.219200 | 1→2 = 66.769600; 2→3 = 63.406400 | 2→3 = 63.406400 | 63.406400 | 64 |

The ns-3 loss-to-retransmit deltas are exact matches to the existing RDQ
simulator rows (`delta_vs_raw_ms = 0.000000`) and differ from Table 2 by
+0.77 ms / -0.59 ms. Completion times also match the existing rows
(930.916800, 989.278400, 990.960000 ms).

No files outside `paper/bonus/ns3_check/` were edited and no commit was made.
