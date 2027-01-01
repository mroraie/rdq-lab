# Receiver-Driven ARQ (RDQ): Analysis of Fault-Recovery Scenarios

## Research question and controlled setting

How does the position and type of a fault affect file integrity and completion time in RDQ? In the eight runs, all files matched the original. Losing the first or the last DATA response required exactly one repeated request, but the increase in completion time was **9.90%** for the first and **268.67%** for the last.

The sender and receiver ran on two ns-3 nodes connected by a full-duplex 5 Mb/s point-to-point link with 2 ms one-way propagation delay. Each run used one UDP transfer of 11,744 bytes (eleven 1,024-byte chunks and a final 480-byte chunk), a four-request window, and an adaptive retransmission timeout (RTO). The RTO estimator uses SRTT/RTTVAR smoothing with a 60 ms floor and a 1 s cap; it starts at the 60 ms floor and doubles on a timeout. Each datagram included a 21-byte RDQ header with type, chunk number, attempt identifier, SNACK timestamp, cumulative acknowledgement, and a CRC32 checksum. Only the fault pattern varied. The baseline had no faults; the retransmission-loss case dropped two successive responses for the same chunk.

**Metrics.** Let T be simulated time in milliseconds from receiver start to delivery of the last byte, not wall-clock runtime. With T₀ = 23.8512 ms in `no-loss`, the time penalty is `Δ = T − T₀` and the relative increase is `100 × Δ / T₀` percent. Useful goodput in decimal Mb/s is `8 × 11,744 / (1,000 × T)`. It counts each delivered file byte once, excludes headers and repeated bytes, and includes time spent waiting for recovery. It is not the physical link rate.

## Implementation

The protocol core is implemented in [`src/rdq/`](src/rdq/) using only the Python standard library. The sender retains the file chunks and answers each valid SNACK by sending the requested chunk with the echoed sequence, attempt, and timestamp. It tracks the cumulative acknowledgement carried by SNACKs, releases fully acknowledged chunks from the head of its buffer, rejects corrupted, stale, or impossible requests, and releases any remaining tail at teardown. The receiver implements the Table 1 state and maintains an Expected Arrival Queue (EAQ) with window four, buffers out-of-order chunks, and releases the contiguous prefix for file delivery.

The receiver exposes the Table 1 variables directly:

| Table 1 variable | Implementation / trace |
|---|---|
| `RCV.UNA` | `Receiver.RCV_UNA` / snapshot `una`, the EAQ left edge |
| `RCV.NXT` | `Receiver.RCV_NXT` / `nxt`, next sequence not yet requested |
| `RCV.ACK` | `Receiver.RCV_ACK` / `ack`, inclusive last delivered byte index |
| `RCV.END` | `Receiver.RCV_END` / `end`, the EAQ right edge |
| `SNACK.SEQ` | `Request.SEQ` / `eaq[].seq`, requested chunk |
| `SNACK.TS` | `Request.TS` / `eaq[].ts_ms`, SNACK send time |
| `SNACK.RTX` | `Request.RTX` / `eaq[].rtx`, retransmission flag |
| `SNACK.OOO` | `Request.OOO` / `eaq[].ooo`, later-response count |

A response matching the current attempt is evidence against earlier pending requests; `SNACK.OOO` increments for each, and three later responses flag a gap in `OPEN`, while the threshold drops to one in `RECOVERY` or `TIMEOUT`. A flagged request is sent again before a new request, has its `SNACK.RTX`/`SNACK.OOO` reset, updates `SNACK.TS`, and moves to the EAQ tail with a fresh attempt identifier. The first order retransmission in `OPEN` becomes the recovery point and enters `RECOVERY`; the response that fills it returns the receiver to `OPEN`. A silent queue head invokes an RTO; the first timeout retries only the head, and a second consecutive timeout without an intervening accepted response marks all pending requests for retry. The timer follows the oldest request in transmission order and a new head starts a fresh interval. An older response can still fill a pending chunk, but it provides no gap evidence and no RTT sample. Duplicates are ignored before they can affect loss detection, and any datagram failing the CRC32 check is rejected before it can change protocol state. Each chunk is limited to eight retries.

`SNACK.TS` is a 32-bit field carrying the low 32 bits of the nanosecond send time, wrapping about every 4.295 s. Matching requires both the attempt and an exact timestamp match; RTT is measured from the receiver's full-precision local send time, so the short saved runs are unaffected by wrap. A very late duplicate of the same attempt after an exact wrap multiple could alias, which remains a limitation of the 32-bit field.

`RCV.ACK` is receiver state and is only sent inside SNACKs; there is no standalone ACK and no independent final ACK. The sender's `freed` counter advances only when a received SNACK's cumulative acknowledgement covers a chunk's last byte. In `no-loss`, 8 chunks were freed by SNACK ACKs and 4 remained for teardown; in `retransmission-loss`, the chunk-0 gap prevented acknowledgement progress and all 12 were freed at teardown; in `tail-loss`, the timeout-retry SNACK carried `ACK=11263`, freeing 11 chunks and leaving 1 for teardown. These are reported separately as `sender_reclaimed`, `sender_retained_tail`, and `sender_teardown_released`.

The RTO is adaptive rather than fixed. A matching attempt and echoed timestamp gives an RTT sample that updates SRTT and RTTVAR; the timer is `clamp(SRTT + max(1 ms, 4·RTTVAR), 60 ms, 1000 ms)`. A timeout doubles the RTO, capped at 1000 ms, and a subsequent matching sample recomputes it from the estimator and clears the backoff. On this link the smoothed RTTs are about 6.5–7.2 ms and the computed values fall below the 60 ms floor, so ordinary operation stays at 60 ms. In `tail-loss`, the timeout at 83.001600 ms doubles the timer from 60.0 ms to 120.0 ms, visible in the trace; the matching response at 87.932800 ms recomputes it back to 60.0 ms, which is the final value in `summary.json`.

The ns-3.44 harness in [`src/simulation/`](src/simulation/) and [`src/simulate.py`](src/simulate.py) binds the Python logic to UDP sockets and installs a receive error model. Losses are selected by exact `(type, sequence, attempt)` tuples and discarded at the peer device after traversing the link. The duplicate case sends an extra UDP copy, and the corruption cases flip one bit before the link. The harness asserts the expected device-drop and corruption counts, reconstructs the file, and verifies it byte-for-byte on disk. Key protocol behaviors are also tested by the unit tests in [`tests/test_core.py`](tests/test_core.py) and [`tests/test_receiver_state.py`](tests/test_receiver_state.py).

## Results

All eight runs completed with byte-for-byte equality to the original input and the same SHA-256 digest, `03e390acef0286310c5c1d4935351af5037468460490a221e85b5d4c83a0e201`. Every retry is a receiver-generated repeated SNACK; the sender never retransmits DATA autonomously. An order retry follows evidence from later responses; a timeout retry follows timer expiry. The sent column counts all RDQ datagrams sent, including dropped, corrupted and duplicate copies, in request / response order. The final column separates sender chunks freed by SNACK cumulative ACKs, retained at receiver completion, and released at teardown.

| Scenario | T (ms) | Δ (ms) | Increase (%) | Goodput (Mb/s) | Retries: order / timeout | Sent: SNACK / DATA | Sender chunks: freed / retained / teardown |
|---|---:|---:|---:|---:|---:|---:|---:|
| `no-loss` | 23.8512 | 0.0000 | 0.00 | 3.939 | 0 / 0 | 12 / 12 | 8 / 4 / 4 |
| `data-loss` | 26.2128 | 2.3616 | 9.90 | 3.584 | 1 / 0 | 13 / 13 | 8 / 4 / 4 |
| `retransmission-loss` | 28.5744 | 4.7232 | 19.80 | 3.288 | 2 / 0 | 14 / 14 | 0 / 12 / 12 |
| `request-loss` | 24.5744 | 0.7232 | 3.03 | 3.823 | 1 / 0 | 13 / 12 | 8 / 4 / 4 |
| `tail-loss` | 87.9328 | 64.0816 | 268.67 | 1.068 | 0 / 1 | 13 / 13 | 11 / 1 / 1 |
| `duplicate-data` | 25.5712 | 1.7200 | 7.21 | 3.674 | 0 / 0 | 12 / 13 | 8 / 4 / 4 |
| `corrupt-data` | 26.2128 | 2.3616 | 9.90 | 3.584 | 1 / 0 | 13 / 13 | 8 / 4 / 4 |
| `corrupt-request` | 24.5744 | 0.7232 | 3.03 | 3.823 | 1 / 0 | 13 / 12 | 8 / 4 / 4 |

![Completion time and repeated requests by scenario](rdq-comparison.svg)

## Case-by-case interpretation

**No loss.** The receiver issues the four initial SNACKs at 0.0000 ms. The first DATA arrives at 5.8016 ms, pipelined requests keep the link busy, and the final bytes arrive at 23.8512 ms with zero repeated SNACKs. This run defines the 3.939 Mb/s useful-goodput baseline.

**Data loss.** The first DATA for chunk 0 is sent at 2.0816 ms and dropped at the peer device. Three later responses (chunks 1, 2, and 3) arrive by 10.9616 ms, where the trace records `EAQ gap seq=0 later_responses=3 threshold=3 state=OPEN`. Immediately at 10.9616 ms the receiver emits an order retry SNACK for chunk 0, attempt 2. The retransmitted DATA is sent at 13.0432 ms and accepted at 16.7632 ms; the transfer completes at 26.2128 ms. The retry took 5.8016 ms to return. Other chunks were in flight during that interval, so the file finished only 2.3616 ms (+9.90%) later than the baseline.

**Retransmission loss.** The first DATA for chunk 0 (sent 2.0816 ms) and the retry response to the first repeated SNACK (sent 13.0432 ms) are both dropped. After the receiver enters `RECOVERY` at 10.9616 ms, the gap threshold becomes one, so the next later response at 18.4832 ms yields `EAQ gap seq=0 later_responses=1 threshold=1 state=RECOVERY` and a second order retry (attempt 3) that same instant. The successful DATA arrives at 24.2848 ms, completing the file at 28.5744 ms. The second drop added 2.3616 ms compared with `data-loss`, bringing the total penalty to 19.80% over baseline.

**Request loss.** The receiver sends the initial SNACK for chunk 0 at 0.0000 ms, but the peer device drops it, so the sender never emits its DATA. The receiver sees the same missing-response pattern as a DATA loss, but detection occurs earlier, at 9.3232 ms, because no DATA for the missing request occupies the return link. One repeated SNACK at 9.3232 ms recovers the chunk and the run completes at 24.5744 ms, only 0.7232 ms (+3.03%) above baseline. RDQ thus handles request loss without sender-initiated loss detection.

**Tail loss.** The first DATA for the last chunk (11) is sent at 19.9232 ms and dropped. Because no later chunk exists to provide gap evidence, the order-retry path is never triggered. After chunk 10 is delivered at 23.0016 ms, the EAQ head becomes chunk 11 and its 60 ms timer runs; the trace records `RTO head=11 consecutive=1` at 83.0016 ms, where the doubled RTO is 120.0 ms, followed by a timeout retry SNACK at the same timestamp. The retransmitted DATA is sent at 85.0832 ms and received at 87.9328 ms, completing the transfer; the matching response recomputes the RTO back to 60.0 ms. This is the dominant outlier: +64.0816 ms (+268.67%) and only 1.068 Mb/s. Recovery at the tail must wait for the full RTO because the mechanism relies on subsequent responses for gap detection.

**Duplicate DATA.** An extra copy of DATA for chunk 1 is sent at 2.1632 ms. The original copy is accepted in order at 7.5216 ms, so the extra copy is discarded at 9.2416 ms (`ignore duplicate DATA`) without changing the EAQ or generating a repeated SNACK. Completion is 25.5712 ms, 1.7200 ms (+7.21%) above baseline. The increase comes from link occupancy: the duplicate datagram consumes serialization time on the shared 5 Mb/s link despite being ignored by the protocol.

**Corrupt DATA.** One bit is flipped in the first DATA for chunk 0, sent at 2.0816 ms. The receiver rejects it at 5.8016 ms (`ignore corrupted packet`) before it can modify protocol state. The three later responses flag the gap at 10.9616 ms and trigger one order retry, after which the file completes at 26.2128 ms. The result matches `data-loss` exactly in latency and goodput, confirming that CRC rejection produces the same observable recovery path as a lost DATA packet.

**Corrupt request.** One bit is flipped in the first SNACK for chunk 0 at 0.0000 ms. The sender rejects it at 2.0816 ms before generating any response. The receiver detects the missing response at 9.3232 ms and issues one order retry; completion is 24.5744 ms. The timing matches `request-loss` exactly, showing that corruption protection and loss recovery converge on the same receiver-driven behavior without extra repeated SNACKs.

## Discussion, limitations, and future work

Retry counts alone do not predict completion time. Two order retries added 4.7232 ms, while a single timeout retry added 64.0816 ms. Even with no retries, a duplicate added 1.7200 ms. The distinction is whether the receiver can detect a gap while other packets are still moving, must wait for a timer, or simply loses link capacity to redundant traffic.

The 60 ms floor is a policy choice, not evidence that the estimator is inactive. The saved SRTT values are about 6.5–7.2 ms and the computed RTO stays below the floor, so ordinary operation runs at 60 ms. Tail loss triggers one backoff to 120 ms, visible at the RTO event; the matching reply then recomputes the timer to 60 ms, which is why the final summary field returns to 60.0. Only one timeout occurs, so repeated exponential backoff is not characterized. ACK-driven release is likewise narrower than delivery progress: `RCV.ACK` travels only in later SNACKs, so receiver completion does not guarantee that the sender has freed the file. The no-loss and stable-fault runs freed 8 chunks by ACK and held 4 until teardown; the persistent gap in retransmission-loss held all 12; tail-loss freed 11 and held 1. Reading `freed` as "delivered chunks" or expecting a final ACK would therefore be incorrect.

The experiment is intentionally narrow. It uses a single 11,744-byte input, one deterministic fault pattern per scenario, one controlled link configuration, and a single run per case, so the values are reproducible simulated outcomes rather than estimates with variance or confidence intervals. The RTO floor dominates this low-RTT link, so the estimator is not stressed; the window is fixed at four; connection setup is outside scope, and sender release at teardown is a simulator step rather than an RDQ message; and no TCP/SACK baseline, random loss, reordering sweep, congestion, or multi-flow workload is evaluated. Useful goodput measures unique application bytes over a short transfer interval and excludes startup, so it should not be generalized to long-lived throughput. The corruption and duplication cases are single-packet injections, not sustained error patterns.

Future work should repeat each scenario with randomized fault locations and seeds, report distributions rather than single runs, and sweep RTT, link rate, and RTO floor values so the estimator and its backoff are characterized beyond the floor. Larger files and higher loss rates would exercise window turnover, repeated timeouts, and sender reclamation over many ACK updates. Explicit tail-loss handling, a final acknowledgement or teardown exchange, combined SNACKs, dynamic windows, RACK-style recovery, and a controlled comparison with TCP/SACK would test whether RDQ's low recovery overhead persists under realistic conditions. Measurements of CPU cost and wall-clock runtime would also complement the simulated elapsed times.

## Conclusion

Across all eight scenarios, RDQ reconstructed the 11,744-byte input byte-for-byte with the correct SHA-256 digest, demonstrating correct receiver-driven recovery from DATA loss, repeated DATA loss, SNACK loss, tail loss, duplication, and bit corruption in either direction. The six non-tail fault scenarios incurred at most two repeated SNACKs and completed 0.72 to 4.72 ms after the 23.8512 ms baseline. Tail loss exposed the mechanism's main limitation: without a later response to reveal the gap, recovery waits one full 60 ms floor interval, raising completion time to 87.9328 ms (+268.67%) and reducing useful goodput to 1.068 Mb/s, compared with 3.939 Mb/s in the fault-free case. The adaptive timer remained at its floor during ordinary operation and backed off to 120 ms at the tail; cumulative ACKs freed 8 chunks in stable runs, none before teardown after the persistent gap, and 11 in tail loss, with the remaining tail released only at teardown because there is no independent final ACK. The results support RDQ's effectiveness for receiver-driven recovery in this controlled link while identifying timeout policy at the transfer tail and explicit end-of-transfer acknowledgement as the key areas for improvement.

## Evidence and reproducibility

The [saved summary](bonus/summary.json), [event traces and reconstructed files](bonus/) match the local run byte for byte. Compare the [baseline](bonus/no-loss.trace), [early loss](bonus/data-loss.trace) and [tail loss](bonus/tail-loss.trace) traces to check the timing argument. Count `send SNACK`, `send DATA` and `send extra DATA` separately; the last two together give total DATA transmissions.

Each trace line ends with a receiver/sender state snapshot. For example, the `data-loss` gap event at 10.961600 ms is:

```text
 10.961600 ms  EAQ gap seq=0 later_responses=3 threshold=3 state=OPEN | state={"una":0,"nxt":6,"ack":null,"end":5,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":true,"ooo":3},{"seq":4,"ts_ms":7.5216,"rtx":false,"ooo":0},{"seq":5,"ts_ms":9.2416,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":8.139725,"freed":0}
```

Here `una=0` and `nxt=6` bound the pending work, `ack=null` shows that chunk 0 still blocks in-order delivery, the first EAQ entry has `rtx=true` and `ooo=3`, `rto_ms=60.0` shows the timer floor, and `freed=0` is the sender's independent release counter. For the timeout backoff, the 83.001600 ms RTO line in [`bonus/tail-loss.trace`](bonus/tail-loss.trace) shows `rto_ms=120.0`; its final complete line returns to 60.0 after the matching reply.

After [environment setup](README.md#requirements-and-setup), run these commands from the `project/` directory to reproduce the experiment without overwriting the saved evidence:

```bash
python -B -m unittest discover -s tests
python -B src/simulate.py --output-dir results-repeat
for f in results-repeat/*.received.bin; do cmp results-repeat/original.bin "$f" || exit 1; done
```
