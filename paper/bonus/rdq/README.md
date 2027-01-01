# RDQ-only evaluation for paper sections 6.2, 6.3, and 6.4

This directory contains an executable, RDQ-only reproduction harness for the
three evaluation scenarios in Section 6 of Albalawi (2026), using the **real**
`project/src/rdq` protocol modules without modifying them.

Files:

- `simulator.py` — deterministic discrete-event two-node point-to-point model
  that drives the real RDQ `Sender`, `Receiver`, EAQ, packet codec/CRC32, and
  RTO timer modules. Runs the full grid by default.
- `raw.csv` — 63 result rows: 3 for 6.2, 30 for 6.3, 30 for 6.4.
- `verify.py` — validates the CSV schema and invariants, recomputes derived
  metrics, and deterministically reruns 6.2 against the saved rows.

No files under `project/` were edited, and no git commit was made.

## Why a Python discrete-event model instead of ns-3

The main grid uses an efficient, deterministic Python link model with the real RDQ modules
(`rdq-lab/project/src/rdq`). This is **not an ns-3 run**, so absolute timings
and queue details are model-specific; see Caveats.

## Reused real code and in-process configuration

`simulator.py` imports `rdq.receiver.Receiver`, `rdq.sender.Sender`,
`rdq.eaq`, `rdq.buffer`, `rdq.packet.encode_packet`, and `rdq.timer` from
`project/src/rdq`. It uses `python3 -B` / `sys.dont_write_bytecode` so imports
do not write bytecode into `project/`.

The real course module defaults (`CHUNK_SIZE=1024`, `WINDOW=4`, initial
`RTO_NS=60 ms`) are overridden **only in process** by assigning the relevant
module globals before constructing protocol objects:

| Constant | Value used | Rationale |
|---|---:|---|
| `CHUNK_SIZE` (MSS) | 2048 (6.2), 1500 (6.3/6.4) | scenario payload size |
| `WINDOW` | 4 (6.2), 40 (6.3/6.4) | fixed window per task/paper |
| `RTO_NS` (initial) | 1 s | RFC/TCP-style initial RTO before first RTT sample |
| `RTO_MIN_NS` | 60 ms | real module default floor |
| `RTO_MAX_NS` | 1 s | real module default cap |
| `RTO_GRANULARITY_NS` | 1 ms | real module default (unchanged) |
| `MAX_RETRIES` | 1,000,000 | effectively unlimited; see Caveats |

Using the course default 60 ms initial RTO would expire before the first DATA
returns at RTT 60 ms (about 61.7 ms including serialization) and during the
startup queueing of two BDP-sized streams. Standard initial RTO = 1 s avoids
those pre-sample spurious timeouts. After the first RTT sample the real RDQ
`update_rtt` logic runs unchanged. `MAX_RETRIES` is raised from the course
value 8 so high-BER 60 s runs are not artificially halted; no protocol logic
is changed.

## Link, overhead, loss, and timing model

- Two nodes; full-duplex point-to-point link at 10 Mb/s in each direction.
- One-way propagation delay = RTT / 2 (30 ms for 6.2, 24 ms for 6.3/6.4).
- Serialization is integer-nanosecond and FIFO per direction. Packets queue if
  the link is busy; each packet consumes its full wire serialization time.
- Wire accounting matches the task: **32 B transport (includes UDP) + 20 B IPv4
  + 2 B PPP = 54 B per packet**, plus payload. Thus DATA wire length is
  `MSS + 54`, SNACK wire length is `54`. The real codec emits a compact 21 B
  RDQ header (17 B fields + 4 B CRC32) plus payload; the remaining 33 B per
  packet is counted as lower-layer transport padding/IP/PPP for timing and BER
  and is not passed to the real decoder.
- Losses apply **only to forward DATA**, after the packet has reserved and
  consumed link serialization/propagation (equivalent to a receive-side error
  model). Reverse-path SNACKs are never lost.
- Scripted 6.2 losses are `(seq=0, attempt=1)` for `data-loss` and additionally
  `(seq=0, attempt=2)` for `retransmission-loss`.
- BER loss for a DATA packet of wire length `L` uses per-packet probability
  `1 - (1 - BER)^(8L)` with independent `random.Random(seed)` draws, one draw
  per forward DATA transmission. BER is fixed per run; five seeds are 1..5.
  Seed 0 is used for the deterministic 6.2 rows (no RNG draws there).
- Both streams in 6.3 are separate RDQ sender/receiver pairs sharing the same
  forward and reverse FIFO links. Both receivers start at time 0, stream 0
  before stream 1; event ties are broken by insertion counter.
- Transfer time starts at the receiver's initial SNACK (t = 0) **after**
  handshake/setup. No handshake, socket setup, or connection teardown is
  modeled.
- A run stops at completion for finite scenarios or at the strict cutoff
  `t < 60 s` (events at exactly 60 s are not processed).

Scenario configuration:

| Section | Scenario | MSS | Window | RTT | Streams | File / chunks | Cutoff | Runs |
|---|---|---:|---:|---:|---:|---|---:|---:|
| 6.2 | no-loss, data-loss, retransmission-loss | 2048 | 4 | 60 ms | 1 | 122,880 B = 60 chunks | 60 s | 3 (seed 0) |
| 6.3 | stream | 1500 | 40 | 48 ms | 2 concurrent | 60,000 chunks/stream (90 MB) | 60 s | 5 seeds x 6 BER |
| 6.4 | file | 1500 | 40 | 48 ms | 1 | 4000 chunks = 6,000,000 B | 60 s | 5 seeds x 6 BER |

BER grid: `1e-8, 1e-7, 1e-6, 1e-5, 1e-4, 1e-3`. The 6.3 stream chunk supply
(90 MB per stream) exceeds the maximum deliverable payload in 60 s at 10 Mb/s,
so it never runs out.

## CSV fields and metric definitions

Required columns come first; extra columns follow.

- `section`, `protocol` (`RDQ`), `scenario` (`no-loss`, `data-loss`,
  `retransmission-loss`, `stream`, `file`), `ber` (blank for 6.2), `seed`.
- `elapsed_s`: transfer elapsed time in seconds. 6.3 is always 60.000000. For
  finite scenarios it is completion time if completed, otherwise 60.000000.
- `completed`: `1` if all file bytes delivered in order before cutoff, `0` if
  not; **blank for 6.3 streams** (no finite file completion).
- `delivered_bytes`: in-order application payload bytes delivered by the real
  `Receiver` (sum over streams). Protocol headers excluded.
- `duplicate_bytes`: payload bytes of forward DATA arrivals for a chunk that
  had already been successfully received once (IP-layer duplicate accounting,
  via simulator arrival tracking; real `Receiver.duplicates` also exists).
- `rto_count`: count of receiver timeout callbacks that ran with a non-empty
  EAQ and no failure. This is a timeout-event count, not a retransmission count
  (order-based retries do not increment it).
- `recovery_ms`: **loss-to-retry-initiation delay**, not end-to-end delivery
  recovery. It is the time from the sender-side transmission start of a lost
  DATA copy to the sender-side transmission start of the next DATA copy of the
  same chunk. For 6.2 it refers to the scenario's specified lost copy: the
  original in `data-loss` and the retransmission in `retransmission-loss`; for
  `no-loss` it is blank. For 6.3/6.4 it is the mean over all loss->retry
  transitions initiated before cutoff (including retries that themselves are
  lost). `loss_retry_transitions` gives the sample count. This definition
  produces 66.77 ms and 63.41 ms for 6.2, matching the paper's Table 2 values
  (66 ms, 64 ms), but it does **not** include the retry's propagation/arrival
  delay.
- `goodput_mbps`: `delivered_bytes * 8 / (elapsed_s * 1e6)`, application bytes
  only.
- `efficiency_pct`: `100 * delivered_bytes / (delivered_bytes +
  duplicate_bytes)`; blank when both are zero (undefined ratio). RDQ produced
  zero duplicate bytes in every run here, so efficiency is 100% wherever bytes
  were delivered.
- Extra fields: `loss_retry_transitions`, `data_tx_pkts`,
  `data_dropped_pkts`, `data_arrived_pkts`, `streams`, `mss_bytes`, `window`,
  `rtt_ms`, `rate_mbps`, `file_bytes`, `content_verified` (1 only for
  byte-for-byte verified completed finite files), `notes`.

For finite scenarios the chunk payloads are unique and completion is checked
byte-for-byte against the reconstructed stream (`content_verified=1`). For 6.3
the stream uses one shared payload object to keep memory bounded and only
delivery counts are checked (`content_verified` blank).

## Exact commands

Run from the `rdq-lab` directory (CPU pinning as requested):

```bash
# Run from the repository root
taskset -c 0,1 python3 -B paper/bonus/rdq/simulator.py
```

This writes `paper/bonus/rdq/raw.csv` and prints progress. To run only a
section while debugging:

```bash
taskset -c 0,1 python3 -B paper/bonus/rdq/simulator.py \
  --sections 6.2 --output /tmp/rdq-6.2.csv
```

Validate the produced results (also reruns 6.2 deterministically and compares
it byte-for-byte with the saved 6.2 rows):

```bash
# Run from the repository root
taskset -c 0,1 python3 -B paper/bonus/rdq/verify.py \
  --csv paper/bonus/rdq/raw.csv
```

The full-grid run took about **70 s** wall time on this machine (63 rows).

## Results in `raw.csv` (actual run, not paper values)

Section 6.2 (all complete; content verified; duplicate=0; efficiency=100%):

| scenario | elapsed_s | recovery_ms | rto_count | delivered_bytes | goodput_mbps |
|---|---:|---:|---:|---:|---:|
| no-loss | 0.930917 | (blank) | 0 | 122880 | 1.055991 |
| data-loss | 0.989278 | 66.7696 | 0 | 122880 | 0.993694 |
| retransmission-loss | 0.990960 | 63.4064 | 0 | 122880 | 0.992008 |

Section 6.3, mean +/- SD across seeds (two streams, 60 s, application goodput
summed over both streams):

| BER | delivered_bytes mean | rto_count mean | recovery_ms mean | goodput_mbps mean +/- SD | efficiency |
|---|---:|---:|---:|---:|---:|
| 1e-8 | 72,324,900 | 0 | 109.06 | 9.6433 +/- 0.0006 | 100% |
| 1e-7 | 72,228,000 | 0 | 105.68 | 9.6304 +/- 0.0024 | 100% |
| 1e-6 | 71,365,200 | 0 | 103.76 | 9.5154 +/- 0.0029 | 100% |
| 1e-5 | 63,791,400 | 0 | 101.58 | 8.5055 +/- 0.0171 | 100% |
| 1e-4 | 20,635,500 | 0 | 100.82 | 2.7514 +/- 0.0171 | 100% |
| 1e-3 | 0 | 118 | 1016.80 | 0.0000 +/- 0.0000 | (blank; no bytes) |

Section 6.4, mean +/- SD across seeds (single stream, 6,000,000-byte file):

| BER | completed | elapsed_s | delivered_bytes | rto_count mean | recovery_ms mean | goodput_mbps mean +/- SD |
|---|---:|---:|---:|---:|---:|---:|
| 1e-8 | 5/5 | 5.0221 | 6,000,000 | 0 | 53.02 | 9.5578 +/- 0.0021 |
| 1e-7 | 5/5 | 5.0334 | 6,000,000 | 0 | 52.81 | 9.5362 +/- 0.0053 |
| 1e-6 | 5/5 | 5.1188 | 6,000,000 | 0 | 52.35 | 9.3772 +/- 0.0244 |
| 1e-5 | 5/5 | 5.8923 | 6,000,000 | 0.4 | 51.91 | 8.1465 +/- 0.0562 |
| 1e-4 | 5/5 | 23.7453 | 6,000,000 | 7.8 | 60.87 | 2.0264 +/- 0.1129 |
| 1e-3 | 0/5 | 60.0000 | 0 | 59 | 1016.80 | 0.0000 +/- 0.0000 |

For 6.3 at 1e-3 and 6.4 at 1e-3 no DATA arrived before cutoff; `efficiency_pct`
is blank (0/0), while `recovery_ms` is still defined as the mean loss->retry
initiation delay (dominated by the capped 1 s RTO backoff). All `duplicate_bytes`
values are zero.

## Verification performed

`verify.py` checks:

- required columns present; 3 rows for 6.2, 30 for 6.3, 30 for 6.4; no
  duplicate row keys; all protocols RDQ.
- `goodput_mbps` and `efficiency_pct` recompute from raw counts; `elapsed_s`,
  byte counts, and `rto_count` are valid.
- packet accounting `data_tx_pkts >= data_dropped_pkts + data_arrived_pkts`
  (equality for completed finite runs; the difference in streaming runs is
  in-flight/queued DATA at cutoff).
- 6.2 completion, 122,880 delivered bytes, zero duplicates, 100% efficiency,
  exact packet balance, blank no-loss recovery_ms, and positive recovery delays
  for the two loss scenarios with two dropped copies for retransmission-loss.
- 6.4 completed runs deliver exactly 6,000,000 bytes with zero duplicates and
  `content_verified=1`; incomplete runs end at 60 s with fewer bytes.
- 6.3 has two streams, elapsed 60 s, blank completed, and goodput below the
  10 Mb/s application-payload ceiling.
- deterministic rerun of section 6.2 (`--sections 6.2`) matches the saved 6.2
  rows exactly.

The last run printed:

```text
PASS: 63 rows (3 6.2 + 30 6.3 + 30 6.4); schema, metric recomputation, byte/content, packet-balance, and 6.2 deterministic rerun checks passed
```

## Caveats and limitations

- **Not ns-3 and RDQ-only.** No TCP/SACK comparison is implemented here (task
  scope is RDQ). The Python link model has only FIFO serialization, propagation,
  and forwarding; it omits ns-3 socket queues, IPv4/PPP processing, ARP,
  fragmentation, and device-level details.
- **Handshake/setup omitted.** Timing starts at the first SNACK after setup.
  Absolute completion times (e.g. 6.2 no-loss 0.931 s here) are therefore lower
  than paper values (1.011 s) and should not be compared directly; the paper's
  setup/handshake and ns-3 details are not present. The loss-delay comparison
  in Table 2 (66/64 ms) is matched by the metric definition above.
- **Two-stream oversubscription in 6.3.** Each stream has window 40 of 1500 B
  segments, so two concurrent streams offer about 2x the 60,000 B BDP to a
  10 Mb/s link. The model lets the FIFO queue absorb that, so queueing latency
  and 6.3 goodput (~9.64 Mbps at low BER, close to the 9.65 Mbps payload
  ceiling) are model outcomes; the paper reports ~9.485 Mbps. If the intended
  interpretation was a shared window, results would differ.
- **Loss model.** Losses are independent per DATA packet at the configured BER
  and only on the forward data path; SNACKs are never lost. Corruption is not
  delivered as corrupted payload (it is dropped at the would-be receiver
  arrival). Reverse-path loss and handshake loss are out of scope.
- **Retry limit.** Real `MAX_RETRIES=8` would halt at high BER; it is set to
  1,000,000 to approximate the paper's 60 s cut-off runs without an artificial
  retry ceiling. RTO initial 1 s is also a configured constant (see above).
- **Recovery delay is not delivery delay.** `recovery_ms` measures lost-copy
  transmission to next-copy transmission, not successful arrival at receiver,
  and counts retries that later fail. Use `data_tx_pkts`/`data_arrived_pkts`
  and delivered bytes for delivery outcomes. For 6.3/6.4 it averages many loss
  events; for 6.2 it targets the scenario's named lost copy.
- **6.4 high-BER outcome differs from paper.** Here all five 1e-4 runs complete
  the file (~22-25 s), whereas the paper notes some runs struggled to complete
  under 1e-4. At 1e-3 all runs deliver zero bytes, as expected. These are actual
  model results, not paper numbers.
- **Memory/scale.** 6.3 allocates a 90 MB chunk address space per stream and
  accumulates delivered bytes in the real receiver; it ran within the machine's
  memory and is CPU-pinned to 0,1. No per-chunk trace files are written.
- **Reproducibility.** Deterministic for a fixed seed and code; `verify.py`
  reruns 6.2. Changing constants, event tie order, or Python version may change
  floating boundary results.
