#!/usr/bin/env python3
"""Section 6.5 reordering sensitivity model for RDQ.

A small deterministic discrete-event model of the paper's 1 Mb/s point-to-point
bottleneck with a reordering queue, reusing the modular RDQ receiver/sender/EAQ
logic from ../../../../project/src/rdq by import.  No project files are changed.
"""

from __future__ import annotations

import argparse
import csv
import heapq
import os
import sys
from collections import deque
from pathlib import Path

# Locate the lab checkout from this file: rdq-lab/paper/bonus/reorder/run.py
HERE = Path(__file__).resolve().parent
LAB_ROOT = HERE.parents[2]
PROJECT_SRC = LAB_ROOT / "project" / "src"
if str(PROJECT_SRC) not in sys.path:
    sys.path.insert(0, str(PROJECT_SRC))

import rdq.eaq as eaq_module  # noqa: E402
import rdq.receiver as receiver_module  # noqa: E402
import rdq.timer as timer_module  # noqa: E402
from rdq import (  # noqa: E402
    ACK_NONE,
    DATA,
    SNACK,
    Receiver,
    Sender,
    encode_packet,
)

# ---------------------------------------------------------------------------
# Network / workload parameters from the paper (Section 6.5, Table 5).
# ---------------------------------------------------------------------------
SEGMENT_BYTES = 1500
# 32 B fixed RDQ header (paper Section 6.1) + 20 B IPv4 header.  The paper's
# 0.965521 Mb/s ceiling at "1 Mb/s" corresponds to ~52 B overhead per segment;
# see README caveats for the header/UDP ambiguity.
WIRE_BYTES = SEGMENT_BYTES + 32 + 20
LINK_BPS = 1_000_000
ONE_WAY_PROP_NS = 12_000_000                 # 24 ms RTT base
WIRE_NS = (WIRE_BYTES * 8 * 1_000_000_000) // LINK_BPS
SNACK_WIRE_BYTES = 32
SNACK_SERIAL_NS = (SNACK_WIRE_BYTES * 8 * 1_000_000_000) // LINK_BPS
SIM_NS = 30_000_000_000

# The paper cites RFC 6298 for RTO (initial/min 1 s).  Reusing the project
# Receiver unmodified would use its 60 ms floor; we override that in memory
# for this paper model so a 38-segment window's queueing delay is not a
# timeout (Table 6 reports zero RTOs in all nine cases).
RTO_NS = 1_000_000_000

# "fixed sending rate of around 57 kB" is dimensionally ambiguous.  We model
# it as a fixed 57,000 B send window: 38 * 1500 B segments.  This is also the
# smallest natural window reading that keeps the 1 Mb/s bottleneck busy in
# all severe-reordering cases (the project default of 4 segments starves the
# link while a reordered segment is held; see README).
WINDOW_SEGMENTS = 38
TOTAL_SEGMENTS = 4000  # 6 MB; enough that the 30 s stream never completes

CASES = (
    ("none", 1),
    ("none", 3),
    ("none", 4),
    ("mild", 1),
    ("mild", 3),
    ("mild", 4),
    ("severe", 1),
    ("severe", 3),
    ("severe", 4),
)

# Scenario -> (out-of-order arrivals per reorder event, trigger every K
# ordinary buffered segments).  Table 5: no reorder 0; mild 2, K=30;
# severe 4, K=10.
SCENARIO = {
    "none": {"level": 0, "trigger": 0},
    "mild": {"level": 2, "trigger": 30},
    "severe": {"level": 4, "trigger": 10},
}


class ConfigurableEAQ(eaq_module.ExpectedArrivalQueue):
    """Project EAQ with a configurable OPEN-state SNACK.OOO threshold.

    The project's Receiver picks threshold 3 in OPEN and 1 otherwise.  We keep
    the receiver code untouched and map its OPEN-state literal 3 to the
    scenario's Fast Retransmit threshold; RECOVERY/TIMEOUT keeps threshold 1
    as in the paper's design.
    """

    def __init__(self, open_threshold: int):
        super().__init__()
        self.open_threshold = open_threshold

    def mark_order_gaps(self, seq, threshold):
        if threshold == 3:
            threshold = self.open_threshold
        return super().mark_order_gaps(seq, threshold)


class ReorderSensitivityModel:
    def __init__(self, scenario: str, threshold: int, window: int = WINDOW_SEGMENTS):
        spec = SCENARIO[scenario]
        self.scenario = scenario
        self.threshold = threshold
        self.level = spec["level"]
        self.trigger = spec["trigger"]
        self.window = window

        # In-memory configuration of the imported project modules.  No files in
        # project/ are written or modified.
        receiver_module.WINDOW = window
        receiver_module.CHUNK_SIZE = SEGMENT_BYTES
        receiver_module.RTO_NS = RTO_NS
        timer_module.RTO_MIN_NS = RTO_NS

        self.now = 0
        self._events: list[tuple[int, int, str, object]] = []
        self._sequence = 0
        self._timer_token = 0

        self._data = bytes(TOTAL_SEGMENTS * SEGMENT_BYTES)
        chunks = [
            self._data[i * SEGMENT_BYTES : (i + 1) * SEGMENT_BYTES]
            for i in range(TOTAL_SEGMENTS)
        ]
        self.sender = Sender(
            chunks,
            lambda *args: None,
            log=lambda message: None,
            wire_send=self._sender_wire_send,
        )
        self.receiver = Receiver(
            len(self._data),
            lambda *args: None,
            lambda: self.now,
            self._set_timer,
            lambda message: None,
            wire_send=self._receiver_wire_send,
        )
        self.receiver.eaq = ConfigurableEAQ(threshold)

        # Bottleneck / reordering queue.
        self.queue: deque[tuple[int, int, int]] = deque()
        self.link_busy = False
        self.held: tuple[int, int, int] | None = None
        self.bypass = 0
        self.buffered_count = 0
        self.arm_reorder = False
        self.reorder_events = 0
        self.link_tx_segments = 0
        self.dropped_at_end = 0
        self.rto_count = 0

    # -- event helpers -----------------------------------------------------
    def _schedule(self, delay_ns: int, kind: str, payload: object) -> None:
        self._sequence += 1
        heapq.heappush(
            self._events, (self.now + delay_ns, self._sequence, kind, payload)
        )

    # -- Receiver/Sender wire callbacks ------------------------------------
    def _receiver_wire_send(
        self, kind, seq, attempt, payload=b"", timestamp=0, cumulative_ack=ACK_NONE
    ):
        # SNACK travels back to the sender on the reverse path.
        self._schedule(
            ONE_WAY_PROP_NS + SNACK_SERIAL_NS,
            "snack_to_sender",
            (seq, attempt, timestamp, cumulative_ack),
        )

    def _sender_wire_send(
        self, kind, seq, attempt, payload=b"", timestamp=0, cumulative_ack=ACK_NONE
    ):
        # DATA is handed to the forward bottleneck immediately.
        self._enqueue_data(seq, attempt, timestamp)

    def _set_timer(self, delay_ns: int | None) -> None:
        self._timer_token += 1
        token = self._timer_token
        if delay_ns is not None:
            self._schedule(delay_ns, "rto", token)

    # -- bottleneck + reordering queue -------------------------------------
    def _enqueue_data(self, seq: int, attempt: int, timestamp: int) -> None:
        packet = (seq, attempt, timestamp)

        if self.held is not None:
            # Later segments pass the held segment: these are the R
            # out-of-order arrivals observed at the receiver.
            self.queue.append(packet)
            self.bypass += 1
            if self.bypass >= self.level:
                self.queue.append(self.held)
                self.held = None
                self.bypass = 0
        elif self.arm_reorder:
            # Start of a reorder event: hold this segment while R following
            # segments are transmitted ahead of it.
            self.held = packet
            self.bypass = 0
            self.arm_reorder = False
            self.reorder_events += 1
        else:
            self.queue.append(packet)
            if self.trigger:
                self.buffered_count += 1
                if self.buffered_count >= self.trigger:
                    self.buffered_count = 0
                    self.arm_reorder = True

        self._kick_link()

    def _kick_link(self) -> None:
        if not self.link_busy and self.queue:
            packet = self.queue.popleft()
            self.link_busy = True
            self.link_tx_segments += 1
            self._schedule(WIRE_NS, "tx_done", packet)

    def _deliver_to_receiver(self, packet: tuple[int, int, int]) -> None:
        seq, attempt, timestamp = packet
        payload = self._data[seq * SEGMENT_BYTES : (seq + 1) * SEGMENT_BYTES]
        datagram = encode_packet(
            DATA, seq, attempt, payload, timestamp, ACK_NONE
        )
        self.receiver.receive(datagram)

    # -- main loop ---------------------------------------------------------
    def run(self) -> dict:
        self.receiver.start()
        while self._events and self._events[0][0] <= SIM_NS:
            time_ns, _, kind, payload = heapq.heappop(self._events)
            self.now = time_ns
            if kind == "snack_to_sender":
                seq, attempt, timestamp, cumulative_ack = payload
                self.sender.receive(
                    encode_packet(
                        SNACK, seq, attempt, b"", timestamp, cumulative_ack
                    )
                )
            elif kind == "tx_done":
                self.link_busy = False
                self._schedule(ONE_WAY_PROP_NS, "rx_data", payload)
                self._kick_link()
            elif kind == "rx_data":
                self._deliver_to_receiver(payload)
            elif kind == "rto":
                if payload == self._timer_token and self.receiver.eaq:
                    self.rto_count += 1
                    self.receiver.timeout()

        delivered_bytes = len(self.receiver.delivered)
        return {
            "scenario": self.scenario,
            "threshold": self.threshold,
            "throughput_mbps": delivered_bytes * 8.0 / SIM_NS * 1_000_000_000 / 1e6,
            "spurious_segments": self.receiver.order_retries,
            "rto_count": self.rto_count,
            "delivered_bytes": delivered_bytes,
            "delivered_segments": delivered_bytes // SEGMENT_BYTES,
            "link_tx_segments": self.link_tx_segments,
            "reordering_events": self.reorder_events,
            "order_retries": self.receiver.order_retries,
            "timeout_retries": self.receiver.timeout_retries,
            "simulation_s": SIM_NS / 1_000_000_000,
            "window_segments": self.window,
            "segment_bytes": SEGMENT_BYTES,
            "wire_bytes": WIRE_BYTES,
            "reorder_level": self.level,
            "trigger_interval_segments": self.trigger,
            "queued_at_end": len(self.queue),
        }


FIELDS = (
    "scenario",
    "threshold",
    "throughput_mbps",
    "spurious_segments",
    "rto_count",
    "delivered_bytes",
    "delivered_segments",
    "link_tx_segments",
    "reordering_events",
    "order_retries",
    "timeout_retries",
    "simulation_s",
    "window_segments",
    "segment_bytes",
    "wire_bytes",
    "reorder_level",
    "trigger_interval_segments",
    "queued_at_end",
)


def pin_one_cpu() -> int | None:
    """Pin this process to one available CPU when the platform supports it."""
    try:
        cpus = sorted(os.sched_getaffinity(0))
        if cpus:
            os.sched_setaffinity(0, {cpus[0]})
            return cpus[0]
    except (AttributeError, OSError):
        pass
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        default=HERE / "raw.csv",
        help="CSV output path (default: reorder/raw.csv)",
    )
    parser.add_argument(
        "--window-segments",
        type=int,
        default=WINDOW_SEGMENTS,
        help="fixed RDQ send window in 1500 B segments (default: 38 = 57 kB)",
    )
    args = parser.parse_args()

    cpu = pin_one_cpu()
    if cpu is not None:
        print(f"CPU affinity: {sorted(os.sched_getaffinity(0))}", file=sys.stderr)

    rows = []
    for scenario, threshold in CASES:
        model = ReorderSensitivityModel(
            scenario, threshold, window=args.window_segments
        )
        row = model.run()
        rows.append(row)
        print(
            f"{scenario:6s} t={threshold}  "
            f"thr={row['throughput_mbps']:.6f}  "
            f"spurious={row['spurious_segments']}  "
            f"rto={row['rto_count']}  "
            f"bytes={row['delivered_bytes']}",
            file=sys.stderr,
        )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {args.out} ({len(rows)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
