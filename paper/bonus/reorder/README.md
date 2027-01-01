# Section 6.5 — RDQ reordering sensitivity (bonus reproduction)

This folder contains a deterministic discrete-event reproduction of **Section 6.5 /
Table 6** of Albalawi (2026), *An Efficient Receiver-Driven Automatic Repeat Request
(RDQ) for Transport Protocols on the Internet*, Electronics 15(4), 802.

It exists only under `rdq-lab/paper/bonus/reorder/`. It imports the modular
`rdq-lab/project/src/rdq` package at runtime and **does not modify anything in
`project/`** or make commits.

## Files

| File | Purpose |
|---|---|
| `run.py` | Runs the nine `(scenario, threshold)` cases and writes `raw.csv`. |
| `raw.csv` | Output with the requested fields plus model metadata. |
| `validate.py` | Structural, invariant, and loose Table 6 checks. |
| `README.md` | Commands, model assumptions, caveats, and validation summary. |

## Commands

Run from the lab root so the repository's virtualenv is used:

```bash
cd rdq-lab
.venv/bin/python -B paper/bonus/reorder/run.py
.venv/bin/python -B paper/bonus/reorder/validate.py
```

`run.py` pins the process to one available CPU with `os.sched_setaffinity`
(when supported) and prints the resulting affinity to stderr. It writes only
`paper/bonus/reorder/raw.csv`. `-B` suppresses bytecode caches inside `project/`.
The run is deterministic and takes well under a few seconds.

Optional model sensitivity (does not overwrite the default `raw.csv` unless
`--out` is given):

```bash
.venv/bin/python -B paper/bonus/reorder/run.py --window-segments 4 --out /tmp/reorder-win4.csv
```

## Requested CSV fields

`scenario` (`none`/`mild`/`severe`), `threshold` (`1`/`3`/`4`), `throughput_mbps`,
`spurious_segments`, `rto_count`, `delivered_bytes`. Extra columns record delivered
and link-transmitted segment counts, reorder events, retries, simulation time,
window/segment/wire sizes, reorder level, trigger interval, and queued segments at
the 30 s cutoff.

## Model and assumptions

Parameters taken from Section 6.5 / Tables 5 and 6:

- Point-to-point bottleneck: **1 Mb/s**, segment payload **1500 B**, base **24 ms RTT**
  (12 ms propagation each way), simulation **30 s**, no packet loss outside reordering.
- Fast Retransmit (OPEN-state SNACK.OOO) thresholds **1 / 3 / 4**; RECOVERY/TIMEOUT
  threshold of **1** as described in Section 4.3.
- Mild reordering: **2** later segments pass a held segment every **30** ordinary
  buffered segments. Severe: **4** pass every **10** ordinary buffered segments.
  No reorder: level 0, no reordering event.

Reuse of the modular project logic:

- `run.py` imports `Receiver`, `Sender`, `encode_packet`, constants, and the
  `ExpectedArrivalQueue` from `project/src/rdq`. A small `ConfigurableEAQ` subclass
  maps the receiver's hard-coded OPEN-state threshold literal `3` to the case
  threshold. RECOVERY/TIMEOUT remains `1`.
- `WINDOW`, `CHUNK_SIZE`, and RTO constants are overridden **in memory only** before
  constructing the receiver. No project file is edited.
- The network/queue is an explicit event loop, not ns-3. It models propagation,
  forward serialization, the reverse SNACK path, receiver/sender callbacks, and the
  reordering queue. The synthetic queue is required because the paper's ns-3
  reordering-queue code was not available (see ref 41 note).

Interpretations chosen because the paper text is not fully specified:

1. **"fixed sending rate of around 57 kB"** is dimensionally ambiguous. We interpret
   it as a fixed **57,000 B send window = 38 × 1500 B segments**. This also keeps the
   1 Mb/s link busy while a reordered segment is held; the project default 4-segment
   window can starve the link during a severe event and lowers severe throughput to
   about 0.88 Mb/s. The default raw run uses 38.
2. **Wire overhead** is 52 B per segment: the paper's stated 32 B fixed RDQ header
   plus 20 B IPv4, giving 1552 B on the wire and a 0.9656 Mb/s payload ceiling.
   If UDP's 8 B is counted outside the 32 B fixed header, the ceiling would be about
   0.9615 Mb/s (about 0.4% lower than Table 6).
3. **RTO**: the paper cites RFC 6298 and reports zero RTOs, so the in-memory RTO
   floor/initial value is set to 1 s. The project Receiver's default 60 ms floor would
   be exceeded by the ~0.4–0.5 s queueing delay of a 38-segment window and would
   produce timeouts absent from Table 6.
4. **Reorder queue rule**: a trigger is armed after K ordinary segments are buffered.
   The next segment is held while the following R segments pass; the held segment is
   then released. The packets inside that reorder burst are excluded from the K
   ordinary-segment counter. This gives an event cycle of `K + R + 1` transmissions:
   `K` buffered, `R` out-of-order arrivals, and one held segment. This reading matches
   the prose that R segments arrive out of order per event and produces counts close
   to Table 6; counting the reorder-burst packets in K would raise spurious counts by
   roughly 5–8% (e.g. about 75 mild and 172 severe). No parameter was fitted to Table 6.
5. **Throughput** is `delivered_bytes × 8 / 30 s / 10^6`, matching the requested field
   definition. Table 6's rates imply a ~29.9155 s active denominator, so its absolute
   byte counts are ~0.3% lower than this model's full-30-s window; relative results
   still agree.
6. The stream is finite in memory (4000 segments = 6 MB) but deliberately never
   completes within 30 s, providing a continuous source.

## Results (`raw.csv`)

| Scenario | Threshold | Throughput (Mb/s) | Spurious segs | RTO | Delivered bytes |
|---|---:|---:|---:|---:|---:|
| none | 1 | 0.965600 | 0 | 0 | 3,621,000 |
| none | 3 | 0.965600 | 0 | 0 | 3,621,000 |
| none | 4 | 0.965600 | 0 | 0 | 3,621,000 |
| mild | 1 | 0.936800 | 73 | 0 | 3,513,000 |
| mild | 3 | 0.965600 | 0 | 0 | 3,621,000 |
| mild | 4 | 0.965600 | 0 | 0 | 3,621,000 |
| severe | 1 | 0.900800 | 161 | 0 | 3,378,000 |
| severe | 3 | 0.900800 | 161 | 0 | 3,378,000 |
| severe | 4 | 0.900800 | 161 | 0 | 3,378,000 |

Qualitative behavior reproduces Table 6: no-reorder is threshold-independent;
mild threshold 1 is the only mild case with spurious retransmissions; threshold 3/4
eliminate mild spurious retransmissions; severe reordering triggers spurious
retransmissions at all three thresholds and lowers throughput to about 0.90 Mb/s;
RTO count is zero throughout.

## Validation

`validate.py` checks:

- 9 rows and exact case set; required fields present.
- `rto_count == 0` for all cases; non-negative spurious; positive throughput.
- `throughput_mbps == delivered_bytes * 8 / simulation_s / 1e6` per row.
- No-reorder results identical across thresholds 1/3/4.
- Mild threshold 3 and 4 have zero spurious; mild 1 has nonzero spurious and lower
  throughput than mild 3.
- Severe all thresholds have nonzero spurious and throughput below mild default.
- Approximate link accounting: delivered bytes are within two 1500 B segments of
  `baseline_bytes - spurious_segments * 1500`.
- Table 6 comparison with loose tolerances: 1% relative throughput, 10% relative
  spurious count, 1% relative delivered bytes.

Validation result from the committed `raw.csv`:

```text
PASS: 9 cases, invariants, and loose Table 6 tolerances satisfied.
```

Observed deviations from Table 6: throughput within **0.28%**, spurious counts within
**3.9%** (73 vs 72 mild aggressive; 161 vs 155–160 severe), delivered bytes within
**0.39%**, and RTO exact at 0 in all nine cases. In this model severe thresholds 3 and 4
give the same count because every held segment sees all four later arrivals; the paper's
slight threshold trend (160/158/155) is therefore not reproduced, only its magnitude.

## Reference [41] check

Reference [41] was verified via Crossref and Semantic Scholar:

- Shikha Bakshi and Mohit P. Tahiliani, **"Recent Acknowledgement Support for ns-3
  TCP"**, Workshop on ns-3 (WNS3), 2019, DOI
  `10.1145/3321349.3321352`.
- The paper is about a **RACK (Recent ACK) model for ns-3 TCP**, not a reordering-queue
  implementation. The abstract says it designs/validates RACK in ns-3.
- No public ns-3 reordering-queue code tied to this reference was found in the
  Crossref/Semantic Scholar metadata or in public GitHub repository searches. The full
  ACM text is closed access and was not obtained.

The paper's prose says the authors used contributions from [41] to implement their
reordering queue; that specific queue implementation was not available. This bonus
therefore implements the queue mechanism from the paper's description and labels that
as a modeling assumption, not an exact ns-3 replica.

## Caveats

- This is a mechanism-level discrete-event reproduction, not a run of the original
  ns-3 code. Exact queue scheduling and header accounting are unspecified/unavailable.
- The 38-segment (57 kB) window interpretation is the largest uncertainty. It changes
  absolute severe throughput if the link can starve; see the `--window-segments 4`
  sensitivity run.
- The paper's mild/severe trigger wording ("every 30/10 buffered segments") does not
  define whether packets inside a reorder burst count toward the trigger. That choice
  explains most of the small spurious-count deviation.
- Table 6's throughput denominator and connection-setup interval are inferred from its
  byte counts; the model omits handshake setup and uses the full 30 s.
- No loss model, reverse-path loss, delayed ACK, congestion control, or time-based
  recovery (RACK) is modeled, consistent with the isolated RDQ validation scenario.
- No project files were changed and no commits were created.
