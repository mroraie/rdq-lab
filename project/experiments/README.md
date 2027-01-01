# Controlled Packet-Loss Rate Sweep

This experiment measures how the RDQ file-transfer prototype responds to a controlled rate of packet loss. It reuses the existing ns-3 simulation (`project/src/simulate.py`, `project/src/simulation/` and `project/src/rdq/`) without changing the protocol, the topology, or the recovery parameters.

## Method

- **Payload:** 100 chunks of 1024 bytes each, exactly 102,400 bytes. The deterministic payload has SHA-256 `99f272e437cdec6d55734c9e3a5bf31ab733ef52f270e04a31d1f229842b8b39`.
- **Loss rates:** 0%, 5%, 10%, and 20% of the 100 chunks. Because the rate is applied to 100 chunks, each trial has an exact count of 0, 5, 10, or 20 dropped packets.
- **What is dropped:** only the **first DATA attempt** for selected chunk positions, i.e. `(DATA, seq, attempt=1)`. Retransmissions (`attempt >= 2`) are clean. No SNACK requests are dropped, and no packets are corrupted or duplicated. Positions are zero-based chunk sequence numbers.
- **Random sampling and pairing:** there are 10 seeds per rate, using the same seeds `0..9` at every rate. For each seed, a full random permutation of the 100 positions is generated once, and every rate takes a prefix of that permutation. This gives an exact-size uniformly random subset at each rate, nested across rates, and paired columns across seeds. The sampling is deterministic and reproducible.
- **Network:** real ns-3 (3.44 Python bindings) through `simulate.load_ns3()`. The existing point-to-point link is 5 Mbps with 2 ms one-way delay, two UDP endpoints, and the existing four-request RDQ window. No settings were tuned.
- **Scenario injection:** `rate_sweep.py` temporarily installs a custom `scenarios(chunks)` wrapper that adds one scenario to the existing scenario table, calls the unmodified `simulate.simulate()` function, and restores the original function in a `finally` block. No simulation or protocol code is duplicated.
- **Traces and outputs:** each trial writes received bytes and traces to a `tempfile.TemporaryDirectory`, which is removed after the trial. Public results are written to this directory as `raw.csv` and `summary.json`.
- **Reliability accounting:** the denominator includes every planned/attempted trial, including failures. A trial counts as reliable when it completes with byte equality and confirmed device drops.

## Reproduction

From `rdq-lab/project` (the project directory):

```bash
# From project/, after activating the environment in the main README:
python -B src/rate_sweep.py --output-dir experiments
```

Unit tests for sampling, scoped scenario injection, temp-file cleanup, and all-trial reliability accounting (again from `rdq-lab/project`):

```bash
python -B -m unittest tests.test_rate_sweep -v
```

## Results

All 40 planned trials ran: 4 rates × 10 paired seeds. All 40 succeeded (40/40, reliability **1.000**). Every received file was byte-equal to the payload, and every trial's observed ns-3 device drops matched the requested sample exactly (`DATA` drops = sampled count, `SNACK` drops = 0).

| Loss rate | Requested drops/trial | Completed / attempted | Reliability (all trials) | Byte-equal | Drops confirmed | Completion delay, mean ± SD (ms) | Goodput, mean ± SD (kbps) | Order retries total | Timeout retries total | Mean retries/trial |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0%  | 0  | 10/10 | 1.000 | 10/10 | 10/10 | 176.082 ± 0.000 | 4652.39 ± 0.00 | 0   | 0  | 0.0  |
| 5%  | 5  | 10/10 | 1.000 | 10/10 | 10/10 | 200.406 ± 24.187 | 4134.07 ± 426.90 | 48  | 2  | 5.0  |
| 10% | 10 | 10/10 | 1.000 | 10/10 | 10/10 | 215.073 ± 26.862 | 3854.95 ± 409.55 | 98  | 2  | 10.0 |
| 20% | 20 | 10/10 | 1.000 | 10/10 | 10/10 | 277.184 ± 38.154 | 3006.91 ± 417.58 | 193 | 7  | 20.0 |

Goodput is useful payload throughput: 102,400 delivered bytes divided by the receiver's completion delay, converted to kilobits per second. It does not include headers, retransmissions, or link-layer overhead. Completion delay is measured in ns-3 from receiver start to completion.

### Paired comparison against 0% loss

Each rate uses the same seeds as the 0% baseline, so each seed forms a paired trial.

| Loss rate | Paired seeds | Mean delay increase (ms) | Delay increase range (ms) | Seeds slower than baseline | Mean goodput change (kbps) | Mean retry increase | Relative mean delay | Relative mean goodput |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5%  | 10 | +24.324  | +11.808 to +70.088   | 10/10 | -518.32  | +5  | +13.8% | -11.1% |
| 10% | 10 | +38.992  | +22.974 to +93.936   | 10/10 | -797.44  | +10 | +22.1% | -17.1% |
| 20% | 10 | +101.103 | +55.190 to +165.307  | 10/10 | -1645.48 | +20 | +57.4% | -35.4% |

## Analysis

1. **Reliability did not degrade in this controlled range.** Every trial at 20% first-attempt loss still completed and delivered exactly the original 102,400 bytes. With only first attempts dropped and retransmissions clean, the existing RDQ recovery path recovered every selected chunk within the 100-chunk transfer.

2. **Delay increased monotonically with loss.** Mean completion delay rose from 176.082 ms at 0% to 200.406 ms (+13.8%) at 5%, 215.073 ms (+22.1%) at 10%, and 277.184 ms (+57.4%) at 20%. All 10 seeds were slower than their 0% baseline at each nonzero rate. The effect is not purely proportional to the drop count: the incremental delay per dropped packet is larger at 20% (about 5.05 ms per dropped packet on the paired mean) than at 5% (about 4.86 ms), with visible scatter from whether loss falls near the tail or inside bursts of gap-triggered recovery.

3. **Goodput fell as recovery traffic and delay grew.** Mean useful goodput decreased from 4652.39 kbps at 0% to 4134.07 kbps at 5%, 3854.95 kbps at 10%, and 3006.91 kbps at 20%. That is an 11.1%, 17.1%, and 35.4% reduction respectively. The values are lower than the 5000 kbps link rate even at 0% because the measurement excludes headers and because the sender serves a four-chunk window with per-packet processing/serialization gaps.

4. **Retries were mostly gap-driven, with few timeouts.** Across all trials there were 339 order retries and 11 timeout retries (350 total). At each rate, total retries summed to exactly one retry per dropped chunk (50, 100, and 200 retries at 5%, 10%, and 20%), and mean retries/trial equals the requested drop count. This is consistent with the experiment design: each dropped first attempt elicited a recovery retry, and retransmissions were not lost. Order-based gap recovery dominated; only 11 of 350 retries needed timeout fallback, concentrated at 20% loss where more drops could affect the tail or overlapping windows. There were no duplicate-data or corrupted-packet counts.

5. **Drop accounting and byte equality were exact.** For every trial, the ns-3 receive error model reported exactly the sampled number of DATA drops and zero SNACK drops, matching the scenario rule set. The internal `simulate.simulate()` checks and the sweep's own checks both passed, so the loss manipulation was real device-level loss and not a bookkeeping shortcut.

6. **Seed pairing helps separate loss effects from topology/jitter timing.** Because the same seed uses the same full random ordering at every rate, the paired deltas above compare trials that share their leading drop positions. The ranges show that placement matters: at 5% the worst seed added 70.088 ms, while the best added 11.808 ms; at 20% the range was 55.190 to 165.307 ms.

## Files

- `raw.csv` — one row per trial with rate, seed, sampled drop count and positions, observed device drops, byte-equality result, SHA-256, completion delay, goodput, retry counters, duplicate/corruption counters, and any error.
- `summary.json` — aggregate statistics per rate, paired comparisons against 0%, reliability over all attempted trials, and overall statistics.

## Limitations

- This is a controlled first-attempt-only loss experiment on one fixed ns-3 topology and one 100-chunk payload; it does not measure retransmission loss, request loss, corruption, or path changes.
- Ten seeds per rate give an empirical paired comparison, not a broad confidence-interval study. The sweep deliberately makes drop sets nested across rates for the same seed, which is useful for pairing but is not an independent sample across rates.
- The 5%, 10%, and 20% rates are exact integer fractions of 100 chunks. Other rates or chunk counts need an exact-count or rounding policy that this experiment avoids.
- No performance tuning was attempted; all protocol constants remain the repository defaults.
