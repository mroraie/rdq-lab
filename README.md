# rdq-lab

RDQ Lab is a Python and ns-3 testbed for receiver-driven ARQ reliable file transfer over a single UDP flow. The receiver requests numbered chunks with SNACKs, tracks outstanding requests in an Expected Arrival Queue (EAQ), and recovers from loss through gap detection and a retransmission timer. Each datagram carries a CRC32 checksum so corrupted packets are rejected before they can affect protocol state. The project implements eight fault-injection scenarios and includes a standalone browser interface for running simulations, verifying byte-for-byte delivery, and inspecting event traces.

This project implements the receiver-driven ARQ (RDQ) mechanism from Abdulazaz Albalawi, *An Efficient Receiver-Driven Automatic Repeat Request (RDQ) for Transport Protocols on the Internet*, Electronics 15(4), 802 (2026). Sections 3.2 and 4 and Figure 4 describe the request and loss-recovery mechanisms used here. [Published paper](https://doi.org/10.3390/electronics15040802)

## Run the simulation

Use Linux x86-64 or Ubuntu under WSL2. On this Windows machine, start Ubuntu and use `/mnt/d/network1` for the workspace. The project pins the ns-3.44 Python wheel and was set up for Ubuntu 24.04 with Python 3.12. [ns-3 Python manual](https://www2.nsnam.org/docs/release/3.44/manual/html/python.html) · [Pinned wheel on PyPI](https://pypi.org/project/ns3/3.44.post0/)

```bash
cd /mnt/d/network1
sudo apt-get update
sudo apt-get install -y --no-install-recommends g++ python3-dev python3-venv
python3 -m venv ~/.venvs/network1-rdq
source ~/.venvs/network1-rdq/bin/activate
python -m pip install -r requirements.txt
python -B src/simulate.py
```

On native Linux, replace the `cd` path with the project directory. Keep the environment on the Linux filesystem. The default run generates an 11,744-byte binary file and executes all cases. To run one case or transfer a different file, use `--case`, `--input`, and `--output-dir`.

```bash
python -B src/simulate.py --case retransmission-loss --output-dir results-repeat
python -B src/simulate.py --case no-loss --input /path/to/file.bin --output-dir results-custom
```

Every run keeps the event traces, reconstructed files, and `summary.json` in its output directory. With the built-in input, `original.bin` is also saved there. The program checks the bytes after reading the reconstructed file back from disk and prints a completion time and retry counts for each successful run. An independent comparison for the default output is `cmp results/original.bin results/retransmission-loss.received.bin`.

## Web interface

`src/server.py` serves the static UI in `src/web/` and exposes the existing `src/simulate.py` command over HTTP. The browser code contains no protocol logic; it only reads configuration, starts a run, polls status, and renders the output files.

With the Linux virtual environment activated, start the server from the project directory:

```bash
python -B src/server.py --host 127.0.0.1 --port 8080
```

Open `http://127.0.0.1:8080`. Run inputs and outputs are written under `web_runs/<run-id>/`. The server binds to loopback by default; pass `--host 0.0.0.0` when the browser is on another machine.

## Protocol and simulation

The file sender (`10.1.1.1:9000`) and the receiver (`10.1.1.2:9001`) run on separate ns-3 nodes connected by a full-duplex point-to-point link at 5 Mb/s with 2 ms one-way propagation delay. Both endpoints use ns-3 UDP sockets. The receiver requests a numbered chunk with a Selective Negative Acknowledgment (SNACK), and the sender returns the requested bytes with the same sequence number and attempt identifier.

1. The receiver keeps up to four pending requests in its Expected Arrival Queue (EAQ). It tracks the next chunk to request separately from the next chunk to deliver.
2. A response for the current attempt counts as evidence against every request ahead of it in the EAQ. Three such responses flag a gap in `OPEN`. The threshold is one in `RECOVERY` or `TIMEOUT`. A flagged request is sent again before a new request and moves to the queue tail with a fresh attempt ID and gap counter. The response that fills the recovery point returns the receiver to `OPEN`.
3. A silent queue head triggers a timeout. The first timeout retries only the head. Two consecutive timeouts without an intervening newly accepted response mark all pending requests for retry. The timer follows the oldest request in transmission order, and a new head starts a fresh interval.
4. The receiver buffers out-of-order chunks and releases a contiguous prefix as soon as possible. An older response can still fill a pending chunk. It provides no gap evidence because its former EAQ position has been replaced. A duplicate for a buffered or delivered chunk is ignored before it can affect loss detection or file delivery.

`src/core/rdq.py` implements the Python sender and receiver. `src/simulate.py` wires them to the simulator, injects faults, and verifies the output. A small cppyy adapter exposes packet bytes and callbacks to Python. It installs a receive error model on each point-to-point device. A simulator-only packet tag selects exact `(message type, sequence number, attempt)` tuples for loss, so a dropped datagram traverses the link and is discarded at the peer device before UDP delivery. The receiver and sender use their normal recovery logic in every case. The duplication case sends a second copy through the UDP socket. The corruption cases flip one bit in the selected datagram before it enters the link; the peer detects the mismatch through the CRC32 check and ignores the packet.

## Cases

| Case | Fault | Expected behavior with the built-in input |
|---|---|---|
| `no-loss` | None | First-attempt delivery with zero retries. |
| `data-loss` | First DATA for chunk 0 | Three later responses trigger one selective retry as in Figure 4. |
| `retransmission-loss` | First two DATA responses for chunk 0 | Chunk 0 moves to the EAQ tail after the first retry. A response to a request sent after that retry triggers another retry at the lower recovery threshold. |
| `request-loss` | First SNACK for chunk 0 | The sender never sees the first request. The receiver detects the same missing-response pattern as a DATA drop. |
| `tail-loss` | First DATA for the last chunk | With no later response to expose the gap, the EAQ-head timer triggers the retry. |
| `duplicate-data` | An extra copy of DATA for chunk 1 | The receiver discards the duplicate and delivers the chunk once. |
| `corrupt-data` | One bit flipped in the first DATA for chunk 0 | The receiver rejects the datagram after the CRC32 check; three later responses trigger one selective retry as in `data-loss`. |
| `corrupt-request` | One bit flipped in the first SNACK for chunk 0 | The sender rejects the corrupted request; the receiver detects the missing response and recovers through its normal retry logic. |

For short custom inputs the order threshold may be unreachable, so a missing response can be recovered by timeout. An empty input completes without a UDP transfer. Times are simulated elapsed time from receiver start to delivery of the last byte, so they exclude startup and wall-clock runtime. Retry counts count repeated SNACKs, and device-drop counts come from ns-3.

## Scope and differences from the paper

- The experiment configures a single flow and gives the receiver the input length out of band in place of the paper's three-way handshake. Chunks are 1,024 bytes with a possibly shorter final chunk. The sender retains the file in memory. The 13-byte application header carries a type byte, a 32-bit chunk number, a 32-bit per-chunk attempt identifier echoed by the sender, and a 32-bit CRC32 over the header fields and payload so corrupted packets are discarded. The paper describes optional cumulative ACKs for sender buffer reclamation and a timestamp in the header.
- The timeout is fixed at 60 ms for the controlled link. The paper describes an RTT-based estimator. The demo logs matching-attempt RTTs and limits each chunk to eight retries so persistent loss ends with an error. File data and the receiver's reassembly buffer are kept in memory.
- These scenarios isolate RDQ recovery with a fixed outstanding-request window. They do not reproduce the paper's TCP/SACK comparison, random-error experiments, reordering sweep, or congestion-control evaluation.

## Verification status

The protocol state logic passed local Python checks for EAQ order after retry, older and duplicate response handling, ordered reassembly, and both timeout stages. The ns-3 wheel was installed in the Ubuntu 24.04 WSL virtual environment. The first simulation launch reached UDP socket setup and exposed an ns-3 address-binding conversion error. The project now uses a small C++ binding helper for that conversion. A rerun could not be completed because the WSL invocation was denied in the sandbox and the elevated run request was rejected. This workspace therefore has no measured per-case ns-3 completion times or completed end-to-end file comparisons yet. The status printed by `src/simulate.py` and `results/summary.json` are produced only after a successful run.
