# rdq-lab

RDQ Lab is a Python and ns-3 testbed for receiver-driven ARQ (RDQ) reliable file transfer over a single UDP flow. The receiver requests numbered chunks with SNACKs, tracks outstanding requests in an Expected Arrival Queue (EAQ), detects gaps from later responses, and recovers from silent losses with a retransmission timer. Every datagram carries a CRC32 checksum, so corrupted packets are rejected before they can change protocol state.

The implementation follows the RDQ mechanism described in Abdulazaz Albalawi, *An Efficient Receiver-Driven Automatic Repeat Request (RDQ) for Transport Protocols on the Internet*, Electronics 15(4), 802 (2026). Sections 3.2 and 4 and Figure 4 describe the request and loss-recovery mechanisms used here. The reference paper is included at [`src/Albalawi_2026_RDQ_receiver_driven_ARQ.pdf`](src/Albalawi_2026_RDQ_receiver_driven_ARQ.pdf) ([published version](https://doi.org/10.3390/electronics15040802)).

## Features

- Receiver-driven chunk requests using SNACKs and DATA responses.
- Expected Arrival Queue (EAQ) with a four-request window, gap detection, and two-stage timeout recovery.
- Out-of-order buffering with in-order file reassembly.
- CRC32 corruption detection on every packet.
- Eight fault-injection scenarios: loss, duplicate, and corruption faults in both directions.
- Real ns-3 point-to-point links with two UDP endpoints.
- Byte-for-byte delivery verification and SHA-256 reporting.
- Unit tests for the pure protocol logic.
- Optional browser interface with live logs, result tables, and event traces.
- Reproducible simulation outputs saved in `bonus/`.

## Project layout

```text
.
├── src/
│   ├── core/
│   │   ├── __init__.py       # Public exports for the protocol package
│   │   └── rdq.py            # Pure protocol logic (packets, Sender, Receiver)
│   ├── web/
│   │   ├── index.html        # Browser interface markup
│   │   ├── app.js            # Browser interface logic
│   │   └── styles.css        # Browser interface styles
│   ├── server.py             # HTTP server and simulation runner
│   ├── simulate.py           # ns-3 harness, scenarios, and verification
│   └── Albalawi_2026_RDQ_receiver_driven_ARQ.pdf
├── tests/
│   ├── __init__.py
│   └── test_core.py          # Unit tests for src/core
├── bonus/
│   ├── README.md             # Saved results summary and reproduction steps
│   ├── summary.json
│   ├── original.bin
│   ├── *.received.bin
│   └── *.trace
├── requirements.txt
├── README.md
└── .gitignore
```

`src/core/` contains only the pure protocol logic and imports only the Python standard library. Simulation, HTTP, UI, tests, generated results, and documentation all live outside the core package.

## Requirements and setup

Use Linux x86-64 or Ubuntu under WSL2. On this Windows machine, start Ubuntu and use `/mnt/d/network1` as the workspace path. The project pins the ns-3.44 Python wheel and was set up for Ubuntu 24.04 with Python 3.12. See the [ns-3 Python manual](https://www2.nsnam.org/docs/release/3.44/manual/html/python.html) and the [pinned wheel on PyPI](https://pypi.org/project/ns3/3.44.post0/).

```bash
cd /mnt/d/network1
sudo apt-get update
sudo apt-get install -y --no-install-recommends g++ python3-dev python3-venv
python3 -m venv ~/.venvs/network1-rdq
source ~/.venvs/network1-rdq/bin/activate
python -m pip install -r requirements.txt
```

Keep the virtual environment on the Linux filesystem when using WSL. On native Linux, use the project directory instead of `/mnt/d/network1`.

## Running simulations

Run all scenarios with the built-in input:

```bash
python -B src/simulate.py
```

The built-in input is an 11,744-byte binary file split into 12 chunks. By default, outputs are written to `results/`, which is ignored by Git.

Run a single scenario or transfer a custom file:

```bash
python -B src/simulate.py --case retransmission-loss --output-dir results-repeat
python -B src/simulate.py --case no-loss --input /path/to/file.bin --output-dir results-custom
```

Available `--case` values are `all` (default), `no-loss`, `data-loss`, `retransmission-loss`, `request-loss`, `tail-loss`, `duplicate-data`, `corrupt-data`, and `corrupt-request`.

Each run writes the following files to the output directory:

- `<case>.trace` — timestamped protocol and fault-event trace.
- `<case>.received.bin` — reconstructed file for the scenario.
- `summary.json` — per-case metrics, drop counts, retry counts, corruption counts, elapsed time, SHA-256 digest, and output file names.
- `original.bin` — only when using the built-in input.

The program reads each reconstructed file back from disk and verifies it byte-for-byte against the original input. An independent check for the default built-in input is:

```bash
cmp results/original.bin results/retransmission-loss.received.bin
```

For short custom inputs the gap-detection order threshold may be unreachable, so a missing response is recovered by timeout. An empty input completes without a UDP transfer.

## Scenarios

| Case | Injected fault | Expected behavior with the built-in input |
|---|---|---|
| `no-loss` | None | First-attempt delivery with zero retries. |
| `data-loss` | First DATA for chunk 0 is dropped | Three later responses expose the EAQ gap and trigger one selective order retry as in Figure 4. |
| `retransmission-loss` | First two DATA responses for chunk 0 are dropped | Chunk 0 moves to the EAQ tail after the first retry. A response to a request sent after that retry triggers another retry at the lower recovery threshold. |
| `request-loss` | First SNACK for chunk 0 is dropped | The sender never sees the first request. The receiver detects the same missing-response pattern as a DATA drop. |
| `tail-loss` | First DATA for the last chunk is dropped | No later response exposes the gap, so the EAQ-head timer triggers the retry. |
| `duplicate-data` | An extra copy of DATA for chunk 1 is sent | The receiver discards the duplicate and delivers the chunk once. |
| `corrupt-data` | One bit is flipped in the first DATA for chunk 0 | The receiver rejects the datagram after the CRC32 check; three later responses trigger one selective retry as in `data-loss`. |
| `corrupt-request` | One bit is flipped in the first SNACK for chunk 0 | The sender rejects the corrupted request; the receiver detects the missing response and recovers through its normal retry logic. |

Times are simulated elapsed time from receiver start to delivery of the last byte, so they exclude startup and wall-clock runtime. Retry counts count repeated SNACKs, and device-drop counts come from ns-3.

## Protocol and simulation

The file sender (`10.1.1.1:9000`) and the receiver (`10.1.1.2:9001`) run on separate ns-3 nodes connected by a full-duplex point-to-point link at 5 Mb/s with 2 ms one-way propagation delay. Both endpoints use ns-3 UDP sockets.

Each datagram has a 13-byte application header followed by an optional payload:

- `type` — 1 byte: `SNACK` or `DATA`.
- `sequence` — 32-bit chunk number.
- `attempt` — 32-bit per-chunk attempt identifier echoed by the sender.
- `checksum` — 32-bit CRC32 over the header fields and payload.

The receiver requests a numbered chunk with a SNACK, and the sender returns the requested bytes with the same sequence number and attempt identifier. Receiver-driven recovery works as follows:

1. The receiver keeps up to four pending requests in its Expected Arrival Queue (EAQ). It tracks the next chunk to request separately from the next chunk to deliver.
2. A response for the current attempt counts as evidence against every request ahead of it in the EAQ. Three such responses flag a gap in `OPEN`. The threshold is one in `RECOVERY` or `TIMEOUT`. A flagged request is sent again before a new request and moves to the queue tail with a fresh attempt ID and gap counter. The response that fills the recovery point returns the receiver to `OPEN`.
3. A silent queue head triggers a timeout. The first timeout retries only the head. Two consecutive timeouts without an intervening newly accepted response mark all pending requests for retry. The timer follows the oldest request in transmission order, and a new head starts a fresh interval.
4. The receiver buffers out-of-order chunks and releases a contiguous prefix as soon as possible. An older response can still fill a pending chunk, but it provides no gap evidence because its former EAQ position has been replaced. A duplicate for a buffered or delivered chunk is ignored before it can affect loss detection or file delivery.
5. Any datagram with a missing or mismatched CRC32 is ignored by the peer before it can change protocol state. The peer counts it as a corrupted packet in the simulation summary.

`src/core/rdq.py` implements the pure Python sender and receiver. `src/simulate.py` wires them to the simulator, injects faults, and verifies the output. A small cppyy adapter exposes packet bytes and callbacks to Python and installs a receive error model on each point-to-point device. A simulator-only packet tag selects exact `(message type, sequence number, attempt)` tuples for loss, so a dropped datagram traverses the link and is discarded at the peer device before UDP delivery. The duplication case sends a second copy through the UDP socket. The corruption cases flip one bit in the selected datagram before it enters the link; the peer detects the mismatch through the CRC32 check and ignores the packet. The harness asserts that expected corrupted and dropped packet counts are observed.

## Web interface

`src/server.py` serves the static UI in `src/web/` and exposes the `src/simulate.py` command over HTTP. The browser code contains no protocol logic; it only reads configuration, starts a run, polls status, and renders the output files.

With the Linux virtual environment activated, start the server from the project root:

```bash
python -B src/server.py --host 127.0.0.1 --port 8080
```

Open `http://127.0.0.1:8080` in a browser. Run inputs and outputs are written under `web_runs/<run-id>/`. The server binds to loopback by default; pass `--host 0.0.0.0` when the browser is on another machine.

The interface supports selecting an individual scenario or all scenarios, optionally uploading a custom input file, watching live simulation output, inspecting result metrics and retries, downloading output files, and viewing per-scenario event traces.

## Tests

The core protocol tests use only the Python standard library and live outside `src/` and `src/core/`:

```bash
python -B -m unittest discover -s tests
```

The test suite covers packet round trips, header and payload corruption rejection, truncated datagrams, sender request handling, two-stage timeout behavior, and all eight fault scenarios through a deterministic loopback simulation.

## Saved results (`bonus/`)

The `bonus/` folder contains a complete reproducible run of all eight scenarios using the built-in 11,744-byte input, including `original.bin`, `summary.json`, every reconstructed `<case>.received.bin`, every `<case>.trace`, and a results table in `bonus/README.md`. All eight reconstructed files are byte-for-byte equal to `original.bin`.

To regenerate the folder from the project root in Ubuntu/WSL with the ns-3 environment activated:

```bash
python -B src/simulate.py --output-dir bonus
```

## Scope and differences from the paper

- The experiment configures a single flow and gives the receiver the input length out of band in place of the paper's three-way handshake.
- Chunks are 1,024 bytes with a possibly shorter final chunk. The sender retains the file in memory.
- The 13-byte application header carries type, chunk number, attempt identifier, and CRC32 so corrupted packets are discarded. The paper describes optional cumulative ACKs for sender buffer reclamation and a timestamp in the header.
- The timeout is fixed at 60 ms for the controlled link. The paper describes an RTT-based estimator.
- The demo logs matching-attempt RTTs and limits each chunk to eight retries, so persistent loss ends with an error. File data and the receiver's reassembly buffer are kept in memory.
- These scenarios isolate RDQ recovery with a fixed outstanding-request window. They do not reproduce the paper's TCP/SACK comparison, random-error experiments, reordering sweep, or congestion-control evaluation.

## Verification status

The protocol state logic is covered by unit tests outside the core package and passes checks for EAQ order after retry, older and duplicate response handling, ordered reassembly, corruption rejection, and both timeout stages (`python -B -m unittest discover -s tests`). All eight ns-3 scenarios were also completed in the Ubuntu 24.04 WSL virtual environment; every case reconstructed the built-in 11,744-byte input byte-for-byte. In `corrupt-data` and `corrupt-request`, one packet failed the CRC32 check and was ignored, then recovered by the normal retry logic. The status printed by `src/simulate.py` and `summary.json` is produced only after a successful run.
