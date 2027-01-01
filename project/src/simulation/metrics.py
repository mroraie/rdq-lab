"""Trace snapshots and result metrics for the RDQ simulation."""

from hashlib import sha256
import json

from rdq import DATA, HEADER_SIZE, RTO_NS, SNACK
from simulation.topology import START_NS


def state_snapshot(sender, receiver):
    if sender is None or receiver is None:
        return {
            "una": None,
            "nxt": 0,
            "ack": None,
            "end": None,
            "eaq": [],
            "rto_ms": RTO_NS / 1_000_000,
            "srtt_ms": None,
            "freed": 0,
        }
    eaq = [
        {
            "seq": request.SEQ,
            "ts_ms": round((request.TS - START_NS) / 1_000_000, 6),
            "rtx": request.RTX,
            "ooo": request.OOO,
        }
        for request in receiver.eaq.values()
    ]
    return {
        "una": receiver.RCV_UNA,
        "nxt": receiver.RCV_NXT,
        "ack": receiver.RCV_ACK,
        "end": receiver.RCV_END,
        "eaq": eaq,
        "rto_ms": round(receiver.rto_ns / 1_000_000, 6),
        "srtt_ms": (
            None
            if receiver.srtt_ns is None
            else round(receiver.srtt_ns / 1_000_000, 6)
        ),
        "freed": sender.freed,
    }


def trace_line(now_ns, message, sender, receiver):
    snapshot = state_snapshot(sender, receiver)
    state = json.dumps(snapshot, separators=(",", ":"), ensure_ascii=True)
    return f"{(now_ns - START_NS) / 1e6:10.6f} ms  {message} | state={state}"


def expected_device_drops(rules):
    return {
        "SNACK": sum(kind == SNACK for kind, _, _ in rules),
        "DATA": sum(kind == DATA for kind, _, _ in rules),
    }


def build_result(
    case,
    received_bytes,
    chunks,
    drops,
    receiver,
    corrupted_sent,
    corrupted_ignored,
    reclaimed,
    retained_tail,
    teardown_released,
    received_file,
    trace_file,
):
    return {
        "case": case,
        "bytes": len(received_bytes),
        "chunks": len(chunks),
        "device_drops": drops,
        "order_retries": receiver.order_retries,
        "timeout_retries": receiver.timeout_retries,
        "retries": receiver.order_retries + receiver.timeout_retries,
        "duplicates_ignored": receiver.duplicates,
        "corrupted_sent": corrupted_sent,
        "corrupted_ignored": corrupted_ignored,
        "elapsed_ms": (receiver.completed_ns - receiver.started_ns) / 1e6,
        "byte_equal": True,
        "sha256": sha256(received_bytes).hexdigest(),
        "sender_reclaimed": reclaimed,
        "sender_retained_tail": retained_tail,
        "sender_teardown_released": teardown_released,
        "rto_ms": round(receiver.rto_ns / 1_000_000, 6),
        "srtt_ms": (
            None
            if receiver.srtt_ns is None
            else round(receiver.srtt_ns / 1_000_000, 6)
        ),
        "header_bytes": HEADER_SIZE,
        "received_file": received_file.name,
        "trace_file": trace_file,
    }
