#!/usr/bin/env python3
"""Deterministic two-node point-to-point model for RDQ paper sections 6.2-6.4.

The protocol logic is the real project/src/rdq package (Sender, Receiver, EAQ,
packet codec, CRC32 and RTO timer).  The only substituted component is the
network/link layer: an event-driven, full-duplex, byte-serialized 10 Mb/s
point-to-point link with fixed propagation delay.  The network model here is not ns-3 (see README.md).

Losses are applied only to forward DATA packets, after link serialization and
propagation (mirroring a receive-side ns-3 error model).  SNACKs and their
reverse path are never lost.  Every wire packet is charged 32 B transport
(including UDP), 20 B IPv4, and 2 B PPP overhead, independent of the compact
21 B RDQ framing emitted by the real packet codec.
"""

from __future__ import annotations

import argparse
import csv
import heapq
import random
import sys
from pathlib import Path

sys.dont_write_bytecode = True

# Locate the real project modules relative to this file:
# rdq-lab/paper/bonus/rdq/simulator.py -> rdq-lab/project/src
PROJECT_SRC = Path(__file__).resolve().parents[3] / "project" / "src"
if not (PROJECT_SRC / "rdq" / "receiver.py").is_file():
    raise SystemExit(f"real RDQ modules not found at {PROJECT_SRC}")
sys.path.insert(0, str(PROJECT_SRC))

import rdq.constants as CONST  # noqa: E402
import rdq.receiver as RDQ_RECEIVER  # noqa: E402
import rdq.timer as RDQ_TIMER  # noqa: E402
from rdq.packet import encode_packet  # noqa: E402

# Wire overhead requested by the evaluation specification.
TRANSPORT_OVERHEAD = 32  # includes UDP header and RDQ header/padding
IP_OVERHEAD = 20
PPP_OVERHEAD = 2
WIRE_OVERHEAD = TRANSPORT_OVERHEAD + IP_OVERHEAD + PPP_OVERHEAD  # 54 bytes

EV_DATA = 1
EV_SNACK = 2
EV_TIMEOUT = 3

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from experiment_grid import ber_label, load_grid

BERS, SEEDS = load_grid()

# All link rates are 10 Mb/s in the requested scenarios.
RATE_BPS = 10_000_000


def configure_constants(mss: int, window: int, initial_rto_ns: int,
                        min_rto_ns: int, max_rto_ns: int, max_retries: int) -> None:
    """Configure the real modules in-process without editing project files.

    Receiver imported CHUNK_SIZE/WINDOW/RTO_NS/MAX_RETRIES by value and the
    RTO timer imported its bounds by value, so both the constants module and
    the module globals that actually use them are updated.
    """
    CONST.CHUNK_SIZE = mss
    CONST.WINDOW = window
    CONST.RTO_NS = initial_rto_ns
    CONST.RTO_MIN_NS = min_rto_ns
    CONST.RTO_MAX_NS = max_rto_ns
    CONST.MAX_RETRIES = max_retries

    RDQ_RECEIVER.CHUNK_SIZE = mss
    RDQ_RECEIVER.WINDOW = window
    RDQ_RECEIVER.RTO_NS = initial_rto_ns
    RDQ_RECEIVER.MAX_RETRIES = max_retries

    RDQ_TIMER.RTO_MIN_NS = min_rto_ns
    RDQ_TIMER.RTO_MAX_NS = max_rto_ns
    # RTO_GRANULARITY_NS stays at the real module's 1 ms default.


class Stream:
    """One RDQ connection (sender + receiver) sharing the simulated link."""

    __slots__ = (
        "index", "sender", "receiver", "seen_ok",
        "pending_loss_tx", "recovery_sum_ns", "recovery_count",
        "last_recovery_delay_ns", "duplicate_bytes",
        "data_tx_pkts", "data_dropped_pkts", "data_arrived_pkts", "rto_count",
        "timer_active", "timer_token",
    )

    def __init__(self, index: int):
        self.index = index
        self.sender = None
        self.receiver = None
        self.seen_ok: set[int] = set()
        self.pending_loss_tx: dict[int, int] = {}
        self.recovery_sum_ns = 0
        self.recovery_count = 0
        self.last_recovery_delay_ns = None
        self.duplicate_bytes = 0
        self.data_tx_pkts = 0
        self.data_dropped_pkts = 0
        self.data_arrived_pkts = 0
        self.rto_count = 0
        self.timer_active = False
        self.timer_token = 0


class Instance:
    """One simulated run with one or two concurrent RDQ streams."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.heap: list = []
        self.counter = 0
        self.now = 0
        self.rng = random.Random(cfg["seed"]) if cfg["ber"] else None
        self.duplicate_bytes = 0
        self.streams: list[Stream] = []
        self.fwd_busy = 0
        self.rev_busy = 0

    # ---- event scheduler -------------------------------------------------
    def push(self, time_ns: int, event_type: int, *payload) -> None:
        heapq.heappush(self.heap, (time_ns, self.counter, event_type, *payload))
        self.counter += 1

    def enqueue_forward(self, stream_index: int, datagram: bytes,
                        seq: int, attempt: int, payload_len: int) -> None:
        stream = self.streams[stream_index]
        wire_len = payload_len + WIRE_OVERHEAD
        # Capture the actual sender-side transmission start (after queueing).
        serialization_ns = (
            wire_len * 8 * 1_000_000_000 + self.cfg["rate_bps"] - 1
        ) // self.cfg["rate_bps"]
        start_ns = max(self.now, self.fwd_busy)
        end_ns = start_ns + serialization_ns
        self.fwd_busy = end_ns
        arrival_ns = end_ns + self.cfg["rtt_ns"] // 2
        stream.data_tx_pkts += 1

        # Recovery delay: if a previous copy of this chunk was lost, this
        # transmission is the retry; record loss-tx -> retry-tx delay.
        pending_tx = stream.pending_loss_tx.pop(seq, None)
        if pending_tx is not None:
            delay_ns = start_ns - pending_tx
            stream.recovery_sum_ns += delay_ns
            stream.recovery_count += 1
            stream.last_recovery_delay_ns = delay_ns

        dropped = self._drop_decision(seq, attempt, wire_len)
        if dropped:
            stream.data_dropped_pkts += 1
            stream.pending_loss_tx[seq] = start_ns
        self.push(
            arrival_ns, EV_DATA, stream_index, datagram, seq, attempt,
            payload_len, wire_len, start_ns, dropped,
        )

    def enqueue_reverse(self, stream_index: int, datagram: bytes) -> None:
        wire_len = WIRE_OVERHEAD  # empty SNACK payload
        serialization_ns = (
            wire_len * 8 * 1_000_000_000 + self.cfg["rate_bps"] - 1
        ) // self.cfg["rate_bps"]
        start_ns = max(self.now, self.rev_busy)
        end_ns = start_ns + serialization_ns
        self.rev_busy = end_ns
        arrival_ns = end_ns + self.cfg["rtt_ns"] // 2
        self.push(arrival_ns, EV_SNACK, stream_index, datagram)

    # ---- protocol callbacks ---------------------------------------------
    def _set_timer(self, stream_index: int):
        stream = self.streams[stream_index]

        def set_timer(delay_ns):
            stream.timer_token += 1
            if delay_ns is None:
                stream.timer_active = False
                return
            stream.timer_active = True
            self.push(self.now + delay_ns, EV_TIMEOUT, stream_index,
                      stream.timer_token)

        return set_timer

    def _sender_wire_send(self, stream_index: int):
        def wire_send(kind, seq, attempt, payload=b"", timestamp=0,
                      cumulative_ack=None):
            datagram = encode_packet(
                kind, seq, attempt, payload,
                timestamp=timestamp, cumulative_ack=cumulative_ack,
            )
            self.enqueue_forward(
                stream_index, datagram, seq, attempt, len(payload)
            )

        return wire_send

    def _receiver_wire_send(self, stream_index: int):
        def wire_send(kind, seq, attempt, payload=b"", timestamp=0,
                      cumulative_ack=None):
            datagram = encode_packet(
                kind, seq, attempt, payload,
                timestamp=timestamp, cumulative_ack=cumulative_ack,
            )
            self.enqueue_reverse(stream_index, datagram)

        return wire_send

    # ---- setup -----------------------------------------------------------
    def build(self) -> None:
        cfg = self.cfg
        n_chunks = cfg["n_chunks"]
        mss = cfg["mss"]
        file_size = n_chunks * mss

        # Finite files use unique chunk contents so completion can be checked
        # byte-for-byte.  The streaming case uses one shared payload object to
        # keep memory bounded (its delivered bytes are counted, not verified).
        if cfg["unique_chunks"]:
            chunks = []
            for seq in range(n_chunks):
                head = seq.to_bytes(4, "big")
                chunks.append((head + bytes([(seq * 131 + 17) & 0xFF]) *
                               (mss - len(head)))[:mss])
            self.original = b"".join(chunks)
        else:
            shared = (b"RDQ-STREAM-" * ((mss + 10) // 11))[:mss]
            chunks = None
            self.original = None

        for stream_index in range(cfg["n_streams"]):
            stream = Stream(stream_index)
            self.streams.append(stream)
            sock_chunks = list(chunks) if chunks is not None else [shared] * n_chunks

            def send_stub(*args, **kwargs):
                raise RuntimeError("send callback should not be used")

            stream.sender = __import__("rdq.sender", fromlist=["Sender"]).Sender(
                sock_chunks,
                send_stub,
                lambda _message: None,
                wire_send=self._sender_wire_send(stream_index),
            )
            stream.receiver = RDQ_RECEIVER.Receiver(
                file_size,
                send_stub,
                lambda: self.now,
                self._set_timer(stream_index),
                lambda _message: None,
                wire_send=self._receiver_wire_send(stream_index),
            )

        # Both receivers start at simulated time 0, in stream-index order.
        for stream in self.streams:
            stream.receiver.start()

    # ---- event processing ------------------------------------------------
    def _drop_decision(self, seq: int, attempt: int, wire_len: int) -> bool:
        scripted = self.cfg["scripted_drops"]
        if scripted and (seq, attempt) in scripted:
            return True
        ber = self.cfg["ber"]
        if ber:
            bit_error_probability = 1.0 - (1.0 - ber) ** (8 * wire_len)
            return self.rng.random() < bit_error_probability
        return False

    def _on_data(self, event) -> None:
        (_time, _counter, _type, stream_index, datagram, seq, attempt,
         payload_len, wire_len, tx_start_ns, dropped) = event
        stream = self.streams[stream_index]

        if dropped:
            return

        stream.data_arrived_pkts += 1
        if seq in stream.seen_ok:
            self.duplicate_bytes += payload_len
            stream.duplicate_bytes += payload_len
        else:
            stream.seen_ok.add(seq)
        # Always hand the packet to the real Receiver (it accounts duplicates
        # at the protocol layer and ignores stale/unexpected attempts).
        stream.receiver.receive(datagram)

    def _on_snack(self, event) -> None:
        (_time, _counter, _type, stream_index, datagram) = event
        self.streams[stream_index].sender.receive(datagram)

    def _on_timeout(self, event) -> None:
        (_time, _counter, _type, stream_index, token) = event
        stream = self.streams[stream_index]
        if not stream.timer_active or token != stream.timer_token:
            return
        stream.timer_active = False
        receiver = stream.receiver
        if receiver.eaq and not receiver.failure and receiver.completed_ns is None:
            stream.rto_count += 1
        receiver.timeout()

    def run(self) -> None:
        cfg = self.cfg
        cutoff_ns = cfg["cutoff_ns"]
        early_stop = cfg["stop_on_complete"]
        while self.heap:
            time_ns, _counter, event_type, *payload = heapq.heappop(self.heap)
            if time_ns >= cutoff_ns:
                break
            self.now = time_ns
            event = (time_ns, _counter, event_type, *payload)
            if event_type == EV_DATA:
                self._on_data(event)
            elif event_type == EV_SNACK:
                self._on_snack(event)
            else:
                self._on_timeout(event)
            if early_stop and all(
                stream.receiver.completed_ns is not None for stream in self.streams
            ):
                break

    # ---- result ----------------------------------------------------------
    def result(self) -> dict:
        cfg = self.cfg
        streams = self.streams
        delivered_bytes = sum(len(s.receiver.delivered) for s in streams)
        duplicate_bytes = self.duplicate_bytes
        rto_count = sum(s.rto_count for s in streams)
        recovery_count = sum(s.recovery_count for s in streams)
        recovery_sum_ns = sum(s.recovery_sum_ns for s in streams)

        if cfg["stop_on_complete"]:
            completed = all(
                s.receiver.completed_ns is not None for s in streams
            )
            if completed:
                elapsed_ns = max(s.receiver.completed_ns for s in streams)
            else:
                elapsed_ns = cfg["cutoff_ns"]
        else:
            completed = None  # continuous stream: no finite completion event
            elapsed_ns = cfg["cutoff_ns"]

        elapsed_s = elapsed_ns / 1_000_000_000
        goodput_mbps = delivered_bytes * 8 / elapsed_s / 1_000_000 if elapsed_s else None
        total_original = delivered_bytes + duplicate_bytes
        efficiency_pct = (
            100.0 * delivered_bytes / total_original if total_original else None
        )
        if cfg["section"] == "6.2":
            # The scenario's specified lost copy: original in data-loss,
            # retransmission in retransmission-loss.  last_recovery_delay_ns
            # holds the delay for the last such loss->retry transition.
            last_delays = [
                s.last_recovery_delay_ns for s in streams
                if s.last_recovery_delay_ns is not None
            ]
            recovery_ms = (
                last_delays[-1] / 1_000_000 if last_delays else None
            )
        else:
            recovery_ms = (
                recovery_sum_ns / recovery_count / 1_000_000
                if recovery_count else None
            )

        # Content check for finite scenarios when complete.
        content_ok = None
        if cfg["unique_chunks"] and completed:
            content_ok = bytes(streams[0].receiver.delivered) == self.original

        return {
            "section": cfg["section"],
            "protocol": "RDQ",
            "scenario": cfg["scenario"],
            "ber": cfg["ber_label"],
            "seed": cfg["seed"],
            "elapsed_s": elapsed_s,
            "completed": completed,
            "delivered_bytes": delivered_bytes,
            "duplicate_bytes": duplicate_bytes,
            "rto_count": rto_count,
            "recovery_ms": recovery_ms,
            "goodput_mbps": goodput_mbps,
            "efficiency_pct": efficiency_pct,
            "loss_retry_transitions": recovery_count,
            "data_tx_pkts": sum(s.data_tx_pkts for s in streams),
            "data_dropped_pkts": sum(s.data_dropped_pkts for s in streams),
            "data_arrived_pkts": sum(s.data_arrived_pkts for s in streams),
            "streams": cfg["n_streams"],
            "mss_bytes": cfg["mss"],
            "window": cfg["window"],
            "rtt_ms": cfg["rtt_ns"] / 1_000_000,
            "rate_mbps": cfg["rate_bps"] / 1_000_000,
            "file_bytes": cfg["n_chunks"] * cfg["mss"],
            "content_verified": content_ok,
            "notes": cfg["notes"],
        }


def make_config(section: str, scenario: str, mss: int, window: int,
                rtt_ns: int, n_chunks: int, n_streams: int, ber: float,
                seed: int, cutoff_ns: int, stop_on_complete: bool,
                scripted_drops: set, unique_chunks: bool,
                ber_label: str = "", notes: str = "") -> dict:
    return {
        "section": section,
        "scenario": scenario,
        "mss": mss,
        "window": window,
        "rtt_ns": rtt_ns,
        "n_chunks": n_chunks,
        "n_streams": n_streams,
        "ber": ber,
        "ber_label": ber_label,
        "seed": seed,
        "cutoff_ns": cutoff_ns,
        "stop_on_complete": stop_on_complete,
        "scripted_drops": scripted_drops,
        "unique_chunks": unique_chunks,
        "rate_bps": RATE_BPS,
        "notes": notes,
    }


def run_one(cfg: dict) -> dict:
    # Standard TCP initial RTO = 1 s until the first RTT sample, with the real
    # RDQ module's 60 ms floor and 1 s cap after RTT estimation.  This avoids
    # start-up timers firing before the first DATA can return at RTT 60 ms or
    # for the second of two BDP-sized concurrent streams.  Configurable in
    # principle; these are the values used for all reported rows.
    configure_constants(
        mss=cfg["mss"],
        window=cfg["window"],
        initial_rto_ns=cfg["initial_rto_ns"],
        min_rto_ns=cfg["min_rto_ns"],
        max_rto_ns=cfg["max_rto_ns"],
        max_retries=cfg["max_retries"],
    )
    instance = Instance(cfg)
    instance.build()
    instance.run()
    row = instance.result()
    if row["content_verified"] is False:
        raise RuntimeError(f"content verification failed for {cfg}")
    return row


# RTO configuration shared across the grid (see README).
INITIAL_RTO_NS = 1_000_000_000   # RFC-style initial RTO, before first sample
MIN_RTO_NS = 60_000_000          # real module default floor
MAX_RTO_NS = 1_000_000_000       # real module default cap
MAX_RETRIES = 1_000_000          # effectively unlimited inside 60 s runs


def add_rto(cfg: dict) -> dict:
    cfg = dict(cfg)
    cfg["initial_rto_ns"] = INITIAL_RTO_NS
    cfg["min_rto_ns"] = MIN_RTO_NS
    cfg["max_rto_ns"] = MAX_RTO_NS
    cfg["max_retries"] = MAX_RETRIES
    return cfg


def section_62() -> list[dict]:
    out = []
    # 122,880 bytes / 2048 = exactly 60 chunks; 60 s safety cutoff.
    base = dict(
        mss=2048, window=4, rtt_ns=60_000_000, n_chunks=60,
        n_streams=1, ber=0.0, seed=0, cutoff_ns=60_000_000_000,
        stop_on_complete=True, unique_chunks=True,
    )
    for scenario, drops in (
        ("no-loss", set()),
        ("data-loss", {(0, 1)}),
        ("retransmission-loss", {(0, 1), (0, 2)}),
    ):
        cfg = make_config(
            section="6.2", scenario=scenario, ber_label="", notes="",
            scripted_drops=drops, **base,
        )
        out.append(add_rto(cfg))
    return out


def section_63() -> list[dict]:
    out = []
    # Continuous 60 s stream. 90 MB of chunks per stream (60k*1500) is far
    # beyond the 10 Mb/s * 60 s wire capacity, so the window never runs out.
    for ber in BERS:
        label = ber_label(ber)
        for seed in SEEDS:
            cfg = make_config(
                section="6.3", scenario="stream", mss=1500, window=40,
                rtt_ns=48_000_000, n_chunks=60_000, n_streams=2,
                ber=ber, ber_label=label, seed=seed,
                cutoff_ns=60_000_000_000, stop_on_complete=False,
                scripted_drops=set(), unique_chunks=False,
            )
            out.append(add_rto(cfg))
    return out


def section_64() -> list[dict]:
    out = []
    # 4000 segments * 1500 bytes = 6,000,000-byte single-stream file.
    for ber in BERS:
        label = ber_label(ber)
        for seed in SEEDS:
            cfg = make_config(
                section="6.4", scenario="file", mss=1500, window=40,
                rtt_ns=48_000_000, n_chunks=4000, n_streams=1,
                ber=ber, ber_label=label, seed=seed,
                cutoff_ns=60_000_000_000, stop_on_complete=True,
                scripted_drops=set(), unique_chunks=True,
            )
            out.append(add_rto(cfg))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sections", default="6.2,6.3,6.4",
        help="comma-separated sections to run (default all)",
    )
    parser.add_argument(
        "--output", type=Path, default=Path(__file__).with_name("raw.csv"),
        help="CSV output path (default rdq/raw.csv)",
    )
    args = parser.parse_args()
    wanted = [part.strip() for part in args.sections.split(",") if part.strip()]
    configs = []
    for section in wanted:
        if section == "6.2":
            configs.extend(section_62())
        elif section == "6.3":
            configs.extend(section_63())
        elif section == "6.4":
            configs.extend(section_64())
        else:
            parser.error(f"unknown section {section}")

    fields = [
        "section", "protocol", "scenario", "ber", "seed", "elapsed_s",
        "completed", "delivered_bytes", "duplicate_bytes", "rto_count",
        "recovery_ms", "goodput_mbps", "efficiency_pct",
        "loss_retry_transitions",
        "data_tx_pkts", "data_dropped_pkts", "data_arrived_pkts",
        "streams", "mss_bytes", "window", "rtt_ms", "rate_mbps", "file_bytes",
        "content_verified", "notes",
    ]
    rows = []
    for cfg in configs:
        row = run_one(cfg)
        rows.append(row)
        comp = "" if row["completed"] is None else int(row["completed"])
        print(
            f"{row['section']} {row['scenario']:<19} ber={row['ber'] or '-':<6} "
            f"seed={row['seed']} elapsed={row['elapsed_s']:.6f} "
            f"completed={comp} delivered={row['delivered_bytes']} "
            f"dup={row['duplicate_bytes']} rto={row['rto_count']} "
            f"goodput={row['goodput_mbps']:.6f} "
            f"eff={'' if row['efficiency_pct'] is None else format(row['efficiency_pct'], '.4f')}",
            flush=True,
        )

    def fmt(value):
        if value is None:
            return ""
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, float):
            return f"{value:.6f}"
        return value

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: fmt(row[key]) for key in fields})
    print(f"wrote {len(rows)} rows -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
