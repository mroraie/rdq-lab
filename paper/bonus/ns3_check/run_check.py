#!/usr/bin/env python3
"""Independent ns-3 cross-check of the RDQ paper section 6.2 scenarios.

The script copies the project's Python sources and config.json into an
isolated temporary directory, adjusts the copied config for section 6.2, adds
a three-byte UDP-payload pad in the copied channel wrapper so transport
overhead (UDP + RDQ header + pad) is 32 bytes, runs the three scripted
scenarios with ns-3, and compares the DATA seq=0 loss-to-retry send deltas
with paper/bonus/rdq/raw.csv and the paper's Table 2 values.
"""

from __future__ import annotations

import csv
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
LAB_ROOT = HERE.parents[2]
PROJECT_SRC = LAB_ROOT / "project" / "src"
REFERENCE_CSV = LAB_ROOT / "paper" / "bonus" / "rdq" / "raw.csv"
CASES = ("no-loss", "data-loss", "retransmission-loss")
TABLE2_MS = {"data-loss": 66.0, "retransmission-loss": 64.0}
PAD_BYTES = 3
TRACE_RE = re.compile(
    r"^\s*([0-9]+(?:\.[0-9]+)?)\s+ms\s+send DATA seq=0 attempt=(\d+)\b"
)


def copy_and_configure(work_src: Path) -> None:
    """Copy only Python files and config.json, then edit the copies."""
    for source in PROJECT_SRC.rglob("*.py"):
        rel = source.relative_to(PROJECT_SRC)
        target = work_src / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    config_path = PROJECT_SRC / "config.json"
    work_config_path = work_src / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))

    protocol = config["protocol"]
    protocol["chunk_size"] = 2048
    protocol["window"] = 4
    # RTO values match paper/bonus/rdq/simulator.py: initial 1 s, 60 ms floor,
    # 1 s cap, 1 ms granularity; the remaining gains keep project defaults.
    protocol["rto"]["initial_ms"] = 1000
    protocol["rto"]["min_ms"] = 60
    protocol["rto"]["max_ms"] = 1000
    protocol["rto"]["granularity_ms"] = 1

    simulation = config["simulation"]
    simulation["link"]["data_rate_mbps"] = 10
    simulation["link"]["delay_ms"] = 30
    simulation["link"]["mtu_bytes"] = 3000

    config["demo"]["input_bytes"] = 122880
    work_config_path.write_text(
        json.dumps(config, indent=2) + "\n", encoding="utf-8"
    )

    # Pad every UDP payload by three bytes: 21 B RDQ header + 3 B pad + 8 B UDP
    # header = 32 B transport overhead (plus 20 B IPv4 and 2 B PPP on the wire).
    channel_path = work_src / "simulation" / "channel.py"
    channel = channel_path.read_text(encoding="utf-8")
    marker = "from rdq import ACK_NONE, DATA, SNACK, encode_packet\n"
    assert marker in channel
    channel = channel.replace(
        marker,
        marker + f"\nTRANSPORT_PAD_BYTES = {PAD_BYTES}\n",
        1,
    )
    old_corrupt = """        if corrupt:
            # Flip one bit so the packet fails the receiver's CRC32 check.
            datagram[-1] ^= 0x01
            self.corrupted_sent += 1
"""
    new_corrupt = old_corrupt + """        if TRANSPORT_PAD_BYTES:
            datagram.extend([0] * TRANSPORT_PAD_BYTES)
"""
    assert old_corrupt in channel
    channel = channel.replace(old_corrupt, new_corrupt, 1)
    old_drain = """        data = array("B", [0]) * packet.GetSize()
        packet.CopyData(data, len(data))
        endpoint.receive(data.tobytes())
"""
    new_drain = """        data = array("B", [0]) * packet.GetSize()
        packet.CopyData(data, len(data))
        if len(data) < TRANSPORT_PAD_BYTES:
            raise RuntimeError("received UDP datagram shorter than padding")
        endpoint.receive(data[:-TRANSPORT_PAD_BYTES].tobytes())
"""
    assert old_drain in channel
    channel = channel.replace(old_drain, new_drain, 1)
    channel_path.write_text(channel, encoding="utf-8")


def format_ms(value) -> str:
    return "" if value is None else f"{value:.6f}"


def main() -> int:
    if not (PROJECT_SRC / "rdq" / "receiver.py").is_file():
        print(f"project sources not found at {PROJECT_SRC}", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="rdq-ns3-62-") as temporary:
        work_src = Path(temporary) / "src"
        work_src.mkdir()
        copy_and_configure(work_src)

        sys.path.insert(0, str(work_src))
        import simulate  # type: ignore  # noqa: E402

        ns, bridge = simulate.load_ns3()
        original = simulate.make_demo_input()
        chunks = [
            original[i:i + simulate.CHUNK_SIZE]
            for i in range(0, len(original), simulate.CHUNK_SIZE)
        ]
        print(
            f"input={len(original)} bytes chunks={len(chunks)} "
            f"mss={simulate.CHUNK_SIZE} pad={PAD_BYTES} B",
            flush=True,
        )

        results = {}
        runs_root = HERE / "runs"
        runs_root.mkdir(parents=True, exist_ok=True)
        for case in CASES:
            case_dir = runs_root / case
            case_dir.mkdir(parents=True, exist_ok=True)
            result = simulate.simulate(ns, bridge, case, original, chunks, case_dir)
            results[case] = result
            print(
                f"{case:<20} elapsed={result['elapsed_ms']:.6f} ms "
                f"order_retries={result['order_retries']} "
                f"timeout_retries={result['timeout_retries']} "
                f"drops={result['device_drops']}",
                flush=True,
            )

    reference = {}
    with REFERENCE_CSV.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["section"] == "6.2":
                reference[row["scenario"]] = row

    expected_attempts = {
        "no-loss": [1],
        "data-loss": [1, 2],
        "retransmission-loss": [1, 2, 3],
    }
    expected_data_drops = {"no-loss": 0, "data-loss": 1, "retransmission-loss": 2}
    rows = []
    for case in CASES:
        result = results[case]
        if result["bytes"] != 122880 or result["chunks"] != 60:
            raise RuntimeError(f"unexpected transfer size in {case}: {result}")
        if result["byte_equal"] is not True:
            raise RuntimeError(f"byte comparison failed in {case}")
        if result["device_drops"]["DATA"] != expected_data_drops[case]:
            raise RuntimeError(f"unexpected DATA drops in {case}: {result['device_drops']}")

        trace_path = HERE / "runs" / case / f"{case}.trace"
        attempts = []
        for line in trace_path.read_text(encoding="utf-8").splitlines():
            match = TRACE_RE.match(line)
            if match:
                attempts.append((int(match.group(2)), float(match.group(1))))
        attempts.sort()
        attempt_numbers = [attempt for attempt, _ in attempts]
        if attempt_numbers != expected_attempts[case]:
            raise RuntimeError(
                f"seq=0 attempts in {case} are {attempt_numbers}, "
                f"expected {expected_attempts[case]}"
            )
        times = {attempt: time_ms for attempt, time_ms in attempts}
        transitions = []
        for left, right in zip(attempt_numbers, attempt_numbers[1:]):
            transitions.append((left, right, times[right] - times[left]))

        if case == "no-loss":
            compare = None
            ns3_recovery = None
            raw_recovery = None
            table2 = None
        else:
            compare = (2, 3) if case == "retransmission-loss" else (1, 2)
            ns3_recovery = times[compare[1]] - times[compare[0]]
            raw_recovery = float(reference[case]["recovery_ms"])
            table2 = TABLE2_MS[case]

        rows.append({
            "scenario": case,
            "seq": 0,
            "attempts_sent_seq0": ";".join(str(n) for n in attempt_numbers),
            "seq0_attempt_send_ms": ";".join(
                f"{n}:{times[n]:.6f}" for n in attempt_numbers
            ),
            "all_transition_deltas_ms": ";".join(
                f"{left}->{right}:{delta:.6f}"
                for left, right, delta in transitions
            ),
            "compared_lost_attempt": "" if compare is None else compare[0],
            "compared_retry_attempt": "" if compare is None else compare[1],
            "ns3_recovery_ms": format_ms(ns3_recovery),
            "rdq_raw_recovery_ms": format_ms(raw_recovery),
            "table2_recovery_ms": format_ms(table2),
            "delta_vs_raw_ms": format_ms(
                None if ns3_recovery is None else ns3_recovery - raw_recovery
            ),
            "delta_vs_table2_ms": format_ms(
                None if ns3_recovery is None else ns3_recovery - table2
            ),
            "elapsed_ms": f"{result['elapsed_ms']:.6f}",
            "completed": 1,
            "delivered_bytes": result["bytes"],
            "chunks": result["chunks"],
            "byte_equal": int(result["byte_equal"]),
            "order_retries": result["order_retries"],
            "timeout_retries": result["timeout_retries"],
            "duplicates_ignored": result["duplicates_ignored"],
            "device_drops_snack": result["device_drops"]["SNACK"],
            "device_drops_data": result["device_drops"]["DATA"],
            "mss_bytes": simulate.CHUNK_SIZE,
            "window": 4,
            "link_rate_mbps": 10,
            "link_delay_ms": 30,
            "mtu_bytes": 3000,
            "rdq_header_bytes": result["header_bytes"],
            "transport_bytes_padded": 21 + PAD_BYTES + 8,
            "srtt_ms": "" if result["srtt_ms"] is None else f"{result['srtt_ms']:.6f}",
            "rto_ms": f"{result['rto_ms']:.6f}",
            "trace_file": f"runs/{case}/{case}.trace",
            "received_file": f"runs/{case}/{case}.received.bin",
        })

    output = HERE / "results.csv"
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    for row in rows:
        print(
            f"{row['scenario']:<20} seq0 transitions={row['all_transition_deltas_ms']} "
            f"recovery_ms={row['ns3_recovery_ms'] or '-'} "
            f"raw={row['rdq_raw_recovery_ms'] or '-'} "
            f"table2={row['table2_recovery_ms'] or '-'} "
            f"elapsed_ms={row['elapsed_ms']}",
            flush=True,
        )
    print(f"wrote {len(rows)} rows -> results.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
