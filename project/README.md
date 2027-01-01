# Project 15: Reliable Data Transfer over an Unreliable Channel (Python ns-3)

This is the standalone course submission. It implements receiver-driven reliable file transfer (RDQ) over UDP on two ns-3 point-to-point nodes. The receiver requests numbered chunks with SNACKs, tracks outstanding requests in an Expected Arrival Queue (EAQ), rejects corruption with CRC32, and recovers losses through order-based retransmission or an adaptive timeout. All code, tests, saved results, and documentation needed to run and evaluate the submission are in this `project/` directory; the reference PDF is not required.

The design uses the RDQ concepts of Abdulazaz Albalawi, *An Efficient Receiver-Driven Automatic Repeat Request (RDQ) for Transport Protocols on the Internet*, Electronics 15(4), 802 (2026), https://doi.org/10.3390/electronics15040802. This is a course implementation for Project 15, not a replication of Section 6 of the paper; the paper's evaluation is not reproduced.

## Rubric map

| Rubric area | Implementation | Evidence |
|---|---|---|
| Implementation: sequence numbers and ACK | `src/rdq/packet.py` defines the 21-byte wire header with type, 32-bit sequence number, attempt, timestamp, cumulative ACK, and CRC32. The receiver maintains `RCV.UNA`, `RCV.NXT`, `RCV.ACK`, `RCV.END`, and per-request `SNACK.SEQ/TS/RTX/OOO`; the sender echoes requests and releases chunks covered by the SNACK-carried cumulative ACK. There is no standalone ACK packet. | `tests/test_core.py`, `tests/test_receiver_state.py`, and the state snapshots in `bonus/*.trace`. |
| Loss, duplication, corruption | `src/simulate.py` runs eight ns-3 cases covering DATA loss, repeated DATA loss, SNACK loss, tail loss, duplicate DATA, and one-bit corruption in DATA or SNACK. CRC32 rejects corrupted datagrams before state changes; duplicates are ignored before loss detection. | The eight scenarios below, their saved traces, and the loopback tests. |
| Timeout and retransmission | `src/rdq/receiver.py` uses `src/rdq/timer.py` for an adaptive SRTT/RTTVAR RTO (60 ms floor, 1 s cap) with exponential backoff. The first timeout retries only the EAQ head; a second consecutive timeout marks all pending requests for retry. Later responses can also trigger an earlier order-based retry. | `tail-loss` (timer retry), `data-loss` (order retry), traces, and unit tests. |
| Reliability, throughput, delay | Every run verifies reconstructed bytes and SHA-256 against the input. `summary.json` reports elapsed time, retries and drops; the report tabulates reliability, delay penalty, and throughput. | 8/8 byte-identical runs in `bonus/`, `RESULTS_ANALYSIS.md`, and `rdq-comparison.svg`. |
| Different rates | Controlled first-attempt DATA packet loss at different rates is documented in [`experiments/README.md`](experiments/README.md) and implemented in [`src/rate_sweep.py`](src/rate_sweep.py). This is packet loss, not a bit-error-rate (BER) model. | The separate loss-rate sweep; it is not part of the eight fixed cases. |

## Project layout

```text
project/
├── src/
│   ├── rdq/                 # pure protocol, no ns-3 dependencies
│   │   ├── packet.py        # wire format and codec
│   │   ├── checksum.py      # CRC32
│   │   ├── config.py        # validated JSON settings loader
│   │   ├── constants.py     # protocol settings from config.json
│   │   ├── sender.py        # response and cumulative ACK handling
│   │   ├── receiver.py      # requests, recovery and delivery
│   │   ├── buffer.py        # in-order reassembly
│   │   ├── eaq.py           # pending requests and gap tracking
│   │   └── timer.py         # RTT estimation and timeout backoff
│   ├── simulation/          # ns-3 integration
│   │   ├── topology.py      # nodes, link and UDP sockets
│   │   ├── channel.py       # packet faults and ns-3 bridge
│   │   ├── scenarios.py     # eight controlled fault patterns
│   │   └── metrics.py       # snapshots and transfer statistics
│   ├── core/                # backwards-compatible re-exports only
│   ├── config.json          # centralized validated settings
│   ├── simulate.py          # ns-3 harness, eight scenarios, verification
│   ├── rate_sweep.py        # controlled DATA-loss sweep
│   ├── server.py            # optional HTTP server
│   └── web/                 # optional browser interface
├── tests/
├── experiments/README.md    # loss-rate methodology
├── bonus/                   # saved results and traces (see bonus/README.md)
├── results-state/           # preserved copy of the saved run
├── RESULTS_ANALYSIS.md
├── rdq-comparison.svg
├── requirements.txt
└── README.md
```

With `src/` on the Python path, use `from rdq import Sender, Receiver`. `src/rdq/` contains only the pure protocol logic and uses only the Python standard library. Simulation, HTTP, UI, tests, generated results, and documentation live outside it.

## Configuration

All tunable settings live in [`src/config.json`](src/config.json) and are loaded with a standard-library JSON loader inside `rdq/config.py`. The shipped defaults preserve the original protocol, link, demo input, sweep, and HTTP-server behavior. Sections are:

- `protocol`: wire packet type values and `ack_none`, `chunk_size`, `window`, `max_retries`, RTO timing and SRTT/RTTVAR gain constants, gap-detection thresholds (`open` and `recovery`), and the consecutive-timeout count that marks all pending requests.
- `simulation`: start time, point-to-point link data rate, delay, and MTU, IPv4 network base/mask, and the two UDP ports. The demo uses the first two assigned hosts in that network.
- `demo`: deterministic demo input length (`input_bytes`, default 11,744), hash name/block size, and digest counter width/start. The input is the exact prefix of the repeated digest stream, so changing only `input_bytes` retains the original byte prefix.
- `rate_sweep`: chunk count and the configured rate percentages and seeds. Rates must yield exact integer drop counts for that chunk count.
- `server`: host/port defaults, input and request-body byte limits (4 MiB input and 6 MiB body by default), active-run guard (3 by default), minimum free disk bytes, and run-ID length.

`rdq/config.py` rejects malformed JSON, unknown or missing keys, booleans used as numbers, out-of-range values, duplicate ports/rates/seeds/tags, and inconsistent relations: RTO min <= initial <= max, gains summing to one, recovery gap threshold not above open threshold, chunk plus fixed header fitting inside MTU minus IPv4/UDP overhead, demo input within the server input cap and digest/counter limits, rate-sweep drop counts integral, and body limit covering base64 input plus JSON overhead. Limits are capped so public settings cannot request unbounded allocations, loops, or payloads. Invalid configuration fails loudly when a process imports the modules.

Settings are read once at process startup; there is no live reload. Restart long-lived processes after editing `config.json`: restart the HTTP server for server settings (each submitted run also starts a fresh simulation subprocess), and start new simulation or sweep processes for protocol/link/sweep/demo changes. If `src/rdq/` is copied and used standalone without `config.json`, the loader falls back to the built-in defaults matching the shipped file, so the pure protocol package remains importable without sibling modules.

**Replay constraints:** saved results and traces under `bonus/` and `results-state/` correspond to the shipped default configuration. Changing `chunk_size`, `window`, RTO/retry/gap settings, packet types, link rate/delay/MTU, ports, demo input, or sweep parameters changes chunk boundaries, wire traffic, timings, drop sets, or generated input bytes, so runs are not drop-in byte-identical replays of those artifacts. Keep the default configuration to reproduce them. `tests/test_config.py` includes an isolated temporary-copy proof that altered settings change runtime behavior and that invalid settings are rejected.

## Requirements and setup

Use Linux x86-64 or Ubuntu under WSL2. The project pins the ns-3.44 Python wheel and was set up for Ubuntu 24.04 with Python 3.12. See the [ns-3 Python manual](https://www2.nsnam.org/docs/release/3.44/manual/html/python.html) and the [pinned wheel on PyPI](https://pypi.org/project/ns3/3.44.post0/). Run all commands below from this `project/` directory:

```bash
sudo apt-get update
sudo apt-get install -y --no-install-recommends g++ python3-dev python3-venv
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## Running simulations

Run all eight scenarios with the built-in input:

```bash
python -B src/simulate.py
```

By default, outputs are written to `results/`. Run a single case or transfer a custom file:

```bash
python -B src/simulate.py --case retransmission-loss --output-dir results-repeat
python -B src/simulate.py --case no-loss --input /path/to/file.bin --output-dir results-custom
```

Available `--case` values are `all` (default), `no-loss`, `data-loss`, `retransmission-loss`, `request-loss`, `tail-loss`, `duplicate-data`, `corrupt-data`, and `corrupt-request`.

Each run writes `<case>.trace` (timestamped protocol and fault events with JSON state snapshots), `<case>.received.bin` (reconstructed file), `summary.json` (drops, retries, elapsed time, SHA-256, sender reclamation, RTO/SRTT, header size), and `original.bin` when the built-in input is used. Each received file is read back and checked byte-for-byte. An independent check is:

```bash
cmp results/original.bin results/retransmission-loss.received.bin
```

For short custom inputs the gap-detection threshold may be unreachable, so a missing response is recovered by timeout. An empty input completes without a UDP transfer.

## Scenarios

| Case | Injected fault | Expected behavior with the built-in input |
|---|---|---|
| `no-loss` | None | First-attempt delivery with zero retries. |
| `data-loss` | First DATA for chunk 0 is dropped | Three later responses expose the EAQ gap and trigger one selective order retry. |
| `retransmission-loss` | First two DATA responses for chunk 0 are dropped | Chunk 0 moves to the EAQ tail after the first retry. A later response triggers another retry at the lower recovery threshold. |
| `request-loss` | First SNACK for chunk 0 is dropped | The sender never sees the first request. The receiver detects the missing response as a DATA drop. |
| `tail-loss` | First DATA for the last chunk is dropped | No later response exposes the gap, so the EAQ-head timer triggers the retry. |
| `duplicate-data` | An extra copy of DATA for chunk 1 is sent | The receiver discards the duplicate and delivers the chunk once. |
| `corrupt-data` | One bit is flipped in the first DATA for chunk 0 | CRC32 rejects the datagram; three later responses trigger one selective retry. |
| `corrupt-request` | One bit is flipped in the first SNACK for chunk 0 | The sender rejects the corrupted request; the receiver recovers through normal retry logic. |

Times are simulated elapsed time from receiver start to delivery of the last byte. Retry counts count repeated SNACKs; device-drop counts come from ns-3.

## Protocol and simulation

The sender (`10.1.1.1:9000`) and receiver (`10.1.1.2:9001`) run on separate ns-3 nodes connected by a full-duplex 5 Mb/s point-to-point link with 2 ms one-way propagation delay. Each datagram has a 21-byte fixed header: type, sequence, attempt, SNACK timestamp, cumulative acknowledgement (sentinel `0xFFFFFFFF` means nothing delivered), and CRC32 over the header fields and payload.

The receiver keeps up to four pending requests in its EAQ. A matching DATA response counts as evidence against earlier pending requests; three later responses flag a gap in `OPEN`, while the threshold is one in `RECOVERY` or `TIMEOUT`. A flagged request is sent again before a new request, its counters reset, and it moves to the EAQ tail. The first order retransmission enters `RECOVERY`; the response that fills the recovery point returns to `OPEN`. Out-of-order chunks are buffered and the contiguous prefix is released in order.

The timer follows the oldest request in EAQ transmission order. The first timeout retries only the head and doubles the RTO; a second consecutive timeout without an accepted response marks all pending requests for retry. `RCV.ACK` is receiver state carried only inside SNACKs; there is no standalone or independent final ACK. The sender's `freed` counter advances only when a received SNACK covers a chunk's last byte. In `no-loss`, 8 of 12 chunks were freed before teardown; in `retransmission-loss`, none were freed before teardown; in `tail-loss`, 11 were freed before teardown. The report has the full breakdown.

The RTO uses `clamp(SRTT + max(1 ms, 4·RTTVAR), 60 ms, 1000 ms)`. A timeout doubles the RTO (capped at 1 s), and a later matching RTT sample recomputes it and clears the backoff. On this link the computed values are below the 60 ms floor; in `tail-loss`, the timeout doubles the timer to 120 ms, and the matching reply returns it to 60 ms. Each chunk is limited to eight retries. `src/simulate.py` binds Python to ns-3 UDP sockets and installs a receive error model; exact `(type, sequence, attempt)` tuples are dropped at the peer device, duplication sends an extra UDP copy, and corruption flips one bit before the link.

## Tests

```bash
python -B -m unittest discover -s tests
```

The unit tests use only the Python standard library. The protocol suite covers the header and CRC, packet and payload corruption rejection, sender cumulative-ACK release, the receiver state and EAQ, gap and retry behavior, RTT/timestamp gating, timeout backoff, ordered reassembly, and all eight fault scenarios through a deterministic loopback simulation. `tests/test_config.py` covers default compatibility and reproducible demo input, validation of types/ranges/relations, standalone `rdq` import, and altered/invalid config behavior in isolated copies.

## Results and evidence

All eight runs reproduced the 11,744-byte input byte-for-byte with the same SHA-256 digest. Losing the first DATA response increased completion time by 9.90% over the 23.8512 ms baseline; losing the last increased it by 268.67% because the receiver had to wait for its 60 ms timer. See [`RESULTS_ANALYSIS.md`](RESULTS_ANALYSIS.md) for the full table, case analysis, limitations, and trace evidence.

The [`bonus/`](bonus/) folder contains the complete saved eight-case run (`summary.json`, `original.bin`, reconstructed files, and traces), copied from the preserved `results-state/` run. All eight reconstructed files equal `original.bin`. To rebuild the saved evidence from this directory:

```bash
python -B src/simulate.py --output-dir bonus
```

## Scope and limitations

This is a single-flow, deterministic fault-injection experiment with one 11,744-byte input, one link configuration, and one run per case. The receiver learns the input length out of band; chunks are 1,024 bytes; the outstanding-request window is fixed at four; sender tail release is a simulator teardown step, not an RDQ message. The RTO floor dominates this low-RTT link, so repeated backoff is not exercised. The project does not include a TCP/SACK baseline, random-loss experiments, reordering or congestion sweeps, or a multi-flow workload. The controlled loss-rate sweep is separate and linked in the rubric map above; it injects first-attempt DATA packet loss rather than bit errors. `RESULTS_ANALYSIS.md` details the remaining limitations and future work.

## Verification status

The unit tests pass with `python -B -m unittest discover -s tests`. All eight ns-3 scenarios completed with byte-for-byte equality; `corrupt-data` and `corrupt-request` each produced one CRC32 rejection followed by normal recovery. `summary.json` is written only after a successful run.
