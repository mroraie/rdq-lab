#!/usr/bin/env python3
"""Validate rdq/raw.csv and check deterministic reproduction of section 6.2."""

from __future__ import annotations

import argparse
import csv
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIMULATOR = HERE / "simulator.py"
REQUIRED = [
    "section", "protocol", "scenario", "ber", "seed", "elapsed_s",
    "completed", "delivered_bytes", "duplicate_bytes", "rto_count",
    "recovery_ms", "goodput_mbps", "efficiency_pct",
    "loss_retry_transitions", "data_tx_pkts", "data_dropped_pkts",
    "data_arrived_pkts", "streams", "mss_bytes", "window", "rtt_ms",
    "rate_mbps", "file_bytes", "content_verified",
]


def number(row: dict, key: str):
    value = row[key]
    return None if value == "" else float(value)


def integer(row: dict, key: str):
    value = row[key]
    return None if value == "" else int(value)


def close(a: float, b: float, tol: float = 1e-4) -> bool:
    return abs(a - b) <= tol


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=HERE / "raw.csv")
    parser.add_argument("--no-rerun", action="store_true")
    args = parser.parse_args()

    with args.csv.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames or []
        rows = list(reader)
    errors: list[str] = []

    for name in REQUIRED:
        if name not in fields:
            errors.append(f"missing required column {name}")

    by_section = Counter(row["section"] for row in rows)
    for section, expected in (("6.2", 3), ("6.3", 30), ("6.4", 30)):
        if by_section[section] != expected:
            errors.append(
                f"section {section}: {by_section[section]} rows, expected {expected}"
            )

    seen_keys = set()
    for row in rows:
        key = (row["section"], row["scenario"], row["ber"], row["seed"])
        if key in seen_keys:
            errors.append(f"duplicate row key {key}")
        seen_keys.add(key)
        if row["protocol"] != "RDQ":
            errors.append(f"bad protocol {row['protocol']}")
        section = row["section"]
        elapsed = number(row, "elapsed_s")
        delivered = integer(row, "delivered_bytes")
        dup = integer(row, "duplicate_bytes")
        rto = integer(row, "rto_count")
        goodput = number(row, "goodput_mbps")
        efficiency = number(row, "efficiency_pct")
        if elapsed is None or elapsed <= 0:
            errors.append(f"bad elapsed_s in {key}")
        if delivered is None or delivered < 0 or dup is None or dup < 0:
            errors.append(f"bad byte counts in {key}")
        if rto is None or rto < 0:
            errors.append(f"bad rto_count in {key}")
        if elapsed and delivered is not None and goodput is not None:
            expected_goodput = delivered * 8 / elapsed / 1_000_000
            if not close(goodput, expected_goodput, 2e-5):
                errors.append(
                    f"goodput mismatch in {key}: {goodput} != {expected_goodput}"
                )
        total = (delivered or 0) + (dup or 0)
        if total:
            if efficiency is None or not close(
                efficiency, 100.0 * delivered / total, 2e-4
            ):
                errors.append(f"efficiency mismatch in {key}")
        elif efficiency is not None:
            errors.append(f"efficiency should be blank when no bytes in {key}")

        tx = integer(row, "data_tx_pkts")
        dropped = integer(row, "data_dropped_pkts")
        arrived = integer(row, "data_arrived_pkts")
        if tx is None or dropped is None or arrived is None:
            errors.append(f"missing packet counts in {key}")
        elif tx < dropped + arrived:
            errors.append(
                f"packet balance impossible in {key}: tx={tx}, "
                f"dropped={dropped}, arrived={arrived}"
            )

        if section == "6.2":
            if integer(row, "completed") != 1:
                errors.append(f"6.2 not completed in {key}")
            if delivered != 122880 or dup != 0:
                errors.append(f"6.2 byte mismatch in {key}")
            if row["content_verified"] != "1":
                errors.append(f"6.2 content not verified in {key}")
            if efficiency is None or not close(efficiency, 100.0, 1e-6):
                errors.append(f"6.2 efficiency not 100 in {key}")
            if tx != dropped + arrived:
                errors.append(f"6.2 packet balance not exact in {key}")
            recovery = number(row, "recovery_ms")
            if row["scenario"] == "no-loss":
                if recovery is not None:
                    errors.append("no-loss recovery_ms should be blank")
            elif recovery is None or recovery <= 0:
                errors.append(f"missing 6.2 recovery delay in {key}")
            if row["scenario"] == "retransmission-loss":
                if integer(row, "data_dropped_pkts") != 2:
                    errors.append("retransmission-loss should drop 2 DATA copies")
        elif section == "6.3":
            if integer(row, "streams") != 2:
                errors.append(f"6.3 should have two streams in {key}")
            if not close(elapsed, 60.0, 1e-9):
                errors.append(f"6.3 elapsed not 60 s in {key}")
            if row["completed"] != "":
                errors.append(f"6.3 completed should be blank in {key}")
            # Application goodput cannot exceed 10 Mb/s times payload ratio.
            ceiling = 10.0 * 1500 / 1554
            if goodput is not None and goodput > ceiling + 1e-3:
                errors.append(f"6.3 goodput exceeds wire ceiling in {key}")
        elif section == "6.4":
            if integer(row, "streams") != 1:
                errors.append(f"6.4 should have one stream in {key}")
            completed = integer(row, "completed")
            if completed == 1:
                if delivered != 6_000_000 or dup != 0:
                    errors.append(f"6.4 completed byte mismatch in {key}")
                if row["content_verified"] != "1":
                    errors.append(f"6.4 content not verified in {key}")
                if tx != dropped + arrived:
                    errors.append(f"6.4 completed packet balance not exact in {key}")
            elif completed == 0:
                if delivered is None or delivered >= 6_000_000:
                    errors.append(f"6.4 incomplete delivered count invalid in {key}")
                if not close(elapsed, 60.0, 1e-9):
                    errors.append(f"6.4 incomplete elapsed not 60 s in {key}")
            else:
                errors.append(f"6.4 bad completed flag in {key}")

    # Future deterministic rerun of section 6.2 must match raw.csv exactly.
    if not args.no_rerun:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "6.2.csv"
            proc = subprocess.run(
                [sys.executable, "-B", str(SIMULATOR), "--sections", "6.2",
                 "--output", str(target)],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                text=True, check=False,
            )
            if proc.returncode != 0:
                errors.append(f"6.2 rerun failed: {proc.stderr.strip()}")
            else:
                with target.open(newline="", encoding="utf-8") as handle:
                    rerun_rows = list(csv.DictReader(handle))
                original_rows = [r for r in rows if r["section"] == "6.2"]
                if rerun_rows != original_rows:
                    errors.append("6.2 deterministic rerun differs from raw.csv")

    if errors:
        for error in errors[:30]:
            print(f"FAIL: {error}", file=sys.stderr)
        if len(errors) > 30:
            print(f"FAIL: {len(errors) - 30} more errors", file=sys.stderr)
        return 1
    print(
        f"PASS: {len(rows)} rows "
        f"({by_section['6.2']} 6.2 + {by_section['6.3']} 6.3 + "
        f"{by_section['6.4']} 6.4); schema, metric recomputation, byte/content, "
        f"packet-balance, and 6.2 deterministic rerun checks passed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
