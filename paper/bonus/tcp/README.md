# Real ns-3 TCP NewReno vs SACK for paper Sections 6.2–6.4

This directory contains a standalone, real ns-3 simulation of the sender-driven
TCP/SACK comparison described in Sections 6.2, 6.3 and 6.4 of
`Albalawi_2026_RDQ_receiver_driven_ARQ.pdf`.  It uses the ns-3.44 libraries and
headers bundled with this repository's Python wheel (`rdq-lab/.venv`), compiled
as a small C++ program against those shared libraries.  It is **not** a port of
the paper's RDQ protocol, and it does not claim to reproduce the paper's
custom sender-driven implementation bit-for-bit; it is the closest stock ns-3
TCP NewReno/SACK experiment with the paper's fixed-window and loss-model
choices applied.

## Files

- `tcp_sim.cc` — simulation source (ns-3 C++).
- `run_grid.py` — builds into `/tmp/tcp-sim-build/tcp_sim` (never into this
  directory) and runs the complete 126-run grid to `raw.csv`.
- `raw.csv` — measured results (126 data rows + header).

No compiled binary is stored here and no git commit was made.

## Exact commands

Run from the `rdq-lab` repository root:

```bash
NS3=$PWD/.venv/lib/python3.12/site-packages/ns3
mkdir -p /tmp/tcp-sim-build

g++ -O2 -std=c++20 -I$NS3/include paper/bonus/tcp/tcp_sim.cc \
    -L$NS3/lib64 -Wl,-rpath,$NS3/lib64 -Wl,--no-as-needed \
    -lns3.44-internet -lns3.44-point-to-point -lns3.44-network \
    -lns3.44-applications -lns3.44-core -Wl,--as-needed \
    -lpthread -o /tmp/tcp-sim-build/tcp_sim

# Full grid: the runner uses 2 concurrent processes, each pinned with
# taskset -c 2,3:
python3 paper/bonus/tcp/run_grid.py
```

`run_grid.py` repeats the compile step itself and writes
`paper/bonus/tcp/raw.csv`.  On this host the full 126-run grid took a few
minutes with all simulation processes restricted to CPUs 2 and 3.

Single-run examples (one CSV row on stdout):

```bash
# Section 6.2: no-loss / data-loss / retransmission-loss, protocol TCP or SACK
taskset -c 2,3 /tmp/tcp-sim-build/tcp_sim \
    --section=6.2 --protocol=TCP --scenario=no-loss --ber=0 --seed=1

# Section 6.3: infinite streams, 60 s, 2 concurrent streams sharing the link
taskset -c 2,3 /tmp/tcp-sim-build/tcp_sim \
    --section=6.3 --protocol=SACK --scenario=stream --ber=1e-5 --seed=1

# Section 6.4: 4000 x 1500 B file, 60 s limit
taskset -c 2,3 /tmp/tcp-sim-build/tcp_sim \
    --section=6.4 --protocol=TCP --scenario=file --ber=1e-6 --seed=3
```

## Simulated settings (mapped to the paper)

Common to all sections:

- Point-to-point link, 10 Mb/s, two nodes (sender, receiver), MTU 9000 (no IP
  fragmentation), transmit queue 10,000 packets, TCP send/receive buffers 8 MiB.
- Real ns-3 TCP with NewReno loss recovery.  `protocol=TCP` sets
  `TcpSocketBase::Sack=false`; `protocol=SACK` sets it to `true` (SACK blocks
  are then carried in ACKs).
- Fixed congestion window: custom `FixedWindowCongestionOps` returns the fixed
  window bytes from `GetSsThresh` and never grows/shrinks it in
  `IncreaseWindow`; custom `FixedWindowRecovery` keeps cwnd at that value in
  fast recovery.  `LimitedTransmit=false`; delayed ACK disabled
  (`DelAckCount=1`).
- `Timestamp=true`, `WindowScaling=false`: a base TCP header is 20 B + 12 B
  timestamp = 32 B, matching the paper's 32 B header statement when the SACK
  option is absent.  SACK ACKs carry additional option bytes, as in TCP/SACK.
- ns-3 default minimum RTO (1 s); RTT estimator `RttMeanDeviation`.
- Loss error model: a receiver-device `ErrorModel` that acts only on forward
  TCP segments with a non-zero TCP payload (DATA).  SYN/SYN-ACK/ACK and the
  reverse path are never corrupted.  For BER runs each DATA packet is dropped
  with probability `1 - (1-BER)^(8 * PPP-framed packet bytes)`, using a
  dedicated RNG stream seeded by `--seed` (bit-error semantics, not per-packet
  independent of size).
- Application traffic starts at t=0; handshake traffic is included in elapsed
  time.  The paper's reverse path/no handshake-loss assumption is respected by
  the DATA-only filter.

Per section:

| Section | Traffic | MSS | RTT (one-way P2P delay) | Fixed window | Seeds/BERs |
|---|---|---|---|---|---|
| 6.2 | 122,880 B (120 KiB = 60 segments) | 2048 B | 60 ms (30 ms) | 4 segments | 1 deterministic run per protocol/scenario |
| 6.3 | infinite stream, 60 s, **2 concurrent streams** on ports 9001/9002 sharing the link | 1500 B | 48 ms (24 ms) | 40 segments per stream | 5 seeds × 6 BERs (1e-8 … 1e-3) |
| 6.4 | 4000 × 1500 B = 6,000,000 B, one stream, 60 s limit | 1500 B | 48 ms (24 ms) | 40 segments | 5 seeds × 6 BERs (1e-8 … 1e-3) |

Section 6.2 scenarios:

- `no-loss`: no data loss.
- `data-loss`: drop the first forward TCP DATA segment at the receiver.
- `retransmission-loss`: drop the first DATA segment and then also drop its
  first retransmission (first two arrivals of that sequence number).

The six-per-protocol 6.3/6.4 BER values are `1e-8, 1e-7, 1e-6, 1e-5, 1e-4,
1e-3`; seeds are `1..5`.  `run_grid.py` produces 2 protocols × 3 scenarios = 6
rows for 6.2 and 2 protocols × 6 BERs × 5 seeds = 60 rows each for 6.3 and 6.4
(126 rows total).

## CSV fields (`raw.csv`)

Required fields are first, in this order; extra measured columns follow.

| Column | Meaning |
|---|---|
| `section` | `6.2`, `6.3`, or `6.4`. |
| `protocol` | `TCP` (SACK disabled) or `SACK` (SACK enabled). |
| `scenario` | `no-loss`, `data-loss`, `retransmission-loss`, `stream`, or `file`. |
| `ber` | BER for 6.3/6.4; blank for 6.2 (no BER scenario). |
| `seed` | `1..5` for 6.3/6.4; `1` for the deterministic 6.2 run. |
| `elapsed_s` | Completion time if `completed`; otherwise simulation stop time (60 s for stream and incomplete file runs). Includes handshake. |
| `completed` | `1`/`0` for file scenarios (6.2/6.4); blank for the infinite stream scenario. |
| `delivered_bytes` | Unique application bytes returned in order by the receiver TCP socket(s) to the application. |
| `duplicate_bytes` | TCP DATA payload bytes whose sequence range had already arrived at the receiver IP layer (union of TCP sequence intervals, counted on the receiver P2P `MacRx` trace after the error model). Out-of-order first arrivals are not duplicates. |
| `rto_count` | Number of data retransmission-timeout events (ns-3 enters `CA_LOSS` via `ReTxTimeout`); summed over the active sender socket(s). |
| `recovery_ms` | Section 6.2 only: time from the targeted dropped segment's arrival at the receiver to its first successful arrival there; `0.00` for no-loss; blank if not recovered or unavailable (6.3/6.4). |
| `goodput_mbps` | `delivered_bytes * 8 / elapsed_s / 1e6` (application bytes, excludes protocol headers). |
| `efficiency_pct` | `100 * delivered_bytes / (delivered_bytes + duplicate_bytes)`; blank when both are zero (undefined). |
| `actual_losses` | Total forward DATA packets dropped by the error model (all original and retransmitted DATA). |
| `original_losses` | Dropped DATA packets whose sequence range had not previously been attempted. |
| `retrans_losses` | Dropped DATA packets for an already-attempted sequence range (retransmission losses). |
| `retransmissions` | Retransmitted TCP DATA segments observed via `TcpSocketBase::Retransmission` trace (payload > 0). |
| `data_segments_tx` | All TCP DATA transmissions including retransmissions (sender `Tx` trace, payload > 0). |

When a cell is unavailable it is left empty, as requested.  In particular
efficiency is blank for 1e-3 runs where no bytes arrived (0/0), rather than
inventing a numeric zero.

## Validation performed

- Compiled with `g++ 13.3 -O2 -std=c++20` against the wheel's ns-3.44
  headers/libraries; no warnings/errors and no changes to `project/`, `.venv`,
  or packaged files.
- Full grid produced 126 rows: 6 rows for 6.2, 60 for 6.3, 60 for 6.4; 63 rows
  per protocol; every row has 18 comma-separated fields and the header matches
  the 13 required fields plus 5 measured extras.
- Reran `6.3,SACK,stream,1e-5,seed=1` twice and compared stdout exactly; both
  outputs equal the corresponding `raw.csv` row:
  `6.3,SACK,stream,1e-05,1,60.000000,,12577470,16500,81,,1.676996,99.8690,1111,984,127,1119,9636`.
- Checked invariants on all rows: every 6.2 run completed with
  `delivered_bytes=122880`; every 6.3 row has blank `completed` and
  `elapsed_s=60`; every 6.4 completed row has `elapsed_s<=60` and every
  incomplete row has `elapsed_s=60`; non-blank efficiency lies in `[0,100]`;
  blank efficiency rows have zero delivered and zero duplicate bytes.
- Checked no compiled binary exists under `paper/bonus/tcp` and no commit was
  made.

Section 6.2 measured results (deterministic; one row per protocol/scenario):

| Scenario | Protocol | recovery_ms | duplicate_bytes | efficiency_pct | completion_s | rto_count |
|---|---:|---:|---:|---:|---:|---:|
| no-loss | TCP | 0.00 | 0 | 100.0000 | 0.961003 | 0 |
| no-loss | SACK | 0.00 | 0 | 100.0000 | 0.961003 | 0 |
| data-loss | TCP | 66.77 | 0 | 100.0000 | 1.026091 | 0 |
| data-loss | SACK | 66.78 | 0 | 100.0000 | 1.019378 | 0 |
| retransmission-loss | TCP | 933.19 | 90112 | 57.6923 | 1.385752 | 1 |
| retransmission-loss | SACK | 933.18 | 0 | 100.0000 | 1.583929 | 1 |

Reference paper Table 2 reports, respectively, completion 1.011 / 1.069 / 1.076
and 1.270 / 1.661 s, recovery 66 / 66 / 934 ms, and duplicate bytes 6144 (SACK)
and 88,064 (TCP) in the retransmission-loss case.  Our ns-3 RTO recovery is
~933 ms (close to 934 ms), fast-retransmit recovery is ~66.8 ms (close to 66
ms), and the TCP retransmission-loss duplicate volume is 90,112 B (~44
segments vs the paper's 43 segments).  Completion times and the SACK
retransmission-loss duplicate count differ because stock ns-3's fixed-window
SACK scoreboard/recovery behavior is not the paper's custom sender-driven
implementation.

Aggregate 6.3/6.4 results from `raw.csv` (mean ± sample SD across five seeds;
goodput in Mb/s, efficiency in %):

| Section | Protocol | BER | mean goodput | mean efficiency |
|---|---:|---:|---:|---:|
| 6.3 | TCP | 1e-8 | 9.6395 ± 0.0004 | 100.00 |
| 6.3 | TCP | 1e-7 | 9.5889 ± 0.0747 | 99.65 |
| 6.3 | TCP | 1e-6 | 8.5739 ± 0.0764 | 96.80 |
| 6.3 | TCP | 1e-5 | 1.2393 ± 0.1099 | 66.70 |
| 6.3 | TCP | 1e-4 | 0.0211 ± 0.0082 | 29.64 |
| 6.3 | TCP | 1e-3 | 0.0000 ± 0.0000 | blank |
| 6.3 | SACK | 1e-8 | 9.6395 ± 0.0004 | 100.00 |
| 6.3 | SACK | 1e-7 | 9.6216 ± 0.0042 | 100.00 |
| 6.3 | SACK | 1e-6 | 8.8825 ± 0.1164 | 99.99 |
| 6.3 | SACK | 1e-5 | 1.6624 ± 0.0540 | 99.83 |
| 6.3 | SACK | 1e-4 | 0.0107 ± 0.0126 | 100.00 |
| 6.3 | SACK | 1e-3 | 0.0000 ± 0.0000 | blank |
| 6.4 | TCP | 1e-8 | 9.4966 ± 0.0401 | 100.00 |
| 6.4 | TCP | 1e-7 | 9.1737 ± 0.1548 | 100.00 |
| 6.4 | TCP | 1e-6 | 6.3402 ± 0.5103 | 98.48 |
| 6.4 | TCP | 1e-5 | 0.7096 ± 0.0753 | 69.47 |
| 6.4 | TCP | 1e-4 | 0.0093 ± 0.0069 | 24.35 |
| 6.4 | TCP | 1e-3 | 0.0000 ± 0.0000 | blank |
| 6.4 | SACK | 1e-8 | 9.4966 ± 0.0401 | 100.00 |
| 6.4 | SACK | 1e-7 | 9.1871 ± 0.1398 | 100.00 |
| 6.4 | SACK | 1e-6 | 6.4618 ± 0.3795 | 100.00 |
| 6.4 | SACK | 1e-5 | 0.8502 ± 0.1527 | 99.85 |
| 6.4 | SACK | 1e-4 | 0.0065 ± 0.0085 | 100.00 |
| 6.4 | SACK | 1e-3 | 0.0000 ± 0.0000 | blank |

In 6.4, completed files were 5/5 for TCP and SACK at 1e-8/1e-7/1e-6; at 1e-5
SACK completed 3/5 and TCP 0/5; at 1e-4 and 1e-3 none completed within 60 s.
These trends are qualitatively consistent with the paper's Figure 10/11
(SACK degrades more slowly than TCP, but both approach zero at very high BER).
Paper Table 3 values differ from our stock ns-3 numbers (for example paper
1e-5 TCP 0.806 / SACK 3.591 Mb/s vs ours 1.239 / 1.662 Mb/s).  This is expected
for a stock-ns-3 reproduction rather than the paper's custom implementation;
no paper number was copied into `raw.csv`.

## Limitations

- Only TCP (SACK off) and SACK (SACK on) are simulated; RDQ is out of scope and
  no RDQ column/row exists.  This is a two-protocol comparison, not a
  three-protocol replication of Tables 3/4.
- The paper's sender-driven ARQ is approximated by stock ns-3.44 NewReno and
  its SACK scoreboard.  Fixed window behavior is imposed through
  `FixedWindowCongestionOps`/`FixedWindowRecovery`; stock ns-3 still resets cwnd
  to 1 MSS inside `ReTxTimeout` and asserts that at most one segment is in
  flight when that function returns, so the fixed-window restore is deferred
  to a zero-delay event after the timeout.  A zero-length `Send()` wake-up then
  schedules `SendPendingData` to refill the fixed window.  This is an honest
  emulation constraint, not a patch to ns-3 itself.
- SACK's post-RTO scoreboard handling and NewReno's partial-ACK handling are
  stock ns-3 behavior.  As a result, 6.2's SACK retransmission-loss duplicate
  bytes and completion times differ from paper Table 2 (see table above).
- The error model is a custom ns-3 `ErrorModel` restricted to forward TCP DATA
  packets, with per-packet drop probability derived from BER over the full
  PPP-framed packet size.  It rejects handshake/ACK packets by checking TCP
  payload length.  The paper's exact error model implementation (e.g. whether
  it used `RateErrorModel` over payload bytes only, or a particular header
  size) is not specified in the extracted text, so this is a close but
  documented interpretation.  Queue loss is not expected: the transmit queue
  is 10,000 packets and send/receive buffers are 8 MiB; `actual_losses` counts
  error-model DATA drops only.
- Header overhead uses ns-3's timestamp option (32 B base TCP header) and
  disables window scaling.  The paper says RDQ is 32 B and that TCP/SACK match
  it when the SACK option is absent; ns-3 SACK blocks add variable option bytes
  that are not padded to a fixed 32 B.  No IP fragmentation occurs (MTU 9000).
- `goodput_mbps` uses delivered unique application bytes divided by `elapsed_s`
  (completion time when complete, otherwise the 60 s limit).  For 6.4 this is
  not a fixed-60-s average; incomplete runs use 60 s and completed runs use
  their download time.  If the paper used a different denominator for Figure 10,
  absolute 6.4 values will differ.
- `recovery_ms` is instrumented only for the deterministic 6.2 target loss.
  It is blank for 6.3/6.4 because the paper does not report a single recovery
  delay for those scenarios and no value was invented.
- Efficiency is computed from delivered unique application bytes and duplicate
  TCP DATA bytes observed at the receiver P2P `MacRx` trace after the error
  model.  Duplicate accounting uses a per-stream TCP sequence-interval union.
  At 1e-3 no bytes arrive, so `efficiency_pct` is blank rather than a fabricated
  zero.  The paper's Table 4 shows a numerical zero there.
- Section 6.2 uses one deterministic run per cell (seed 1); 6.3/6.4 use five
  seeds per BER/protocol with the same seed set across BERs.  Thus 6.3/6.4
  error-model realizations are paired by seed, not 30 independent seeds.
- Results are ns-3 simulation results, not measurements from a physical testbed,
  and no result was copied, interpolated, or invented from the paper.
