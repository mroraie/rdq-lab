#!/usr/bin/env python3
"""Validate reorder/raw.csv against model invariants and the paper's Table 6.

Exits non-zero on structural failures or large deviations.  The printed
comparison is intentionally explicit: this is a model reproduction, not a
claim that the unavailable ns-3 reordering-queue code was replicated exactly.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = HERE / "raw.csv"

REQUIRED = {
    "scenario",
    "threshold",
    "throughput_mbps",
    "spurious_segments",
    "rto_count",
    "delivered_bytes",
}

# Table 6 of Albalawi (2026), Electronics 15(4), 802.
TABLE6 = {
    ("none", 1): (0.965521, 0, 0, 3_610_500),
    ("none", 3): (0.965521, 0, 0, 3_610_500),
    ("none", 4): (0.965521, 0, 0, 3_610_500),
    ("mild", 1): (0.935837, 72, 0, 3_499_500),
    ("mild", 3): (0.964718, 0, 0, 3_607_500),
    ("mild", 4): (0.964718, 0, 0, 3_607_500),
    ("severe", 1): (0.901340, 160, 0, 3_370_500),
    ("severe", 3): (0.902142, 158, 0, 3_373_500),
    ("severe", 4): (0.903345, 155, 0, 3_378_000),
}

# Tolerances for this model, not the paper's measurement precision.
THR_TOL = 0.01          # 1% relative throughput tolerance
SPURIOUS_TOL = 0.10     # 10% relative spurious-count tolerance (allows 1-6 segs)
BYTES_TOL_FRACTION = 0.01


def load_rows(path: Path):
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        fields = reader.fieldnames or []
    return rows, fields


def f(row, key):
    return float(row[key])


def main() -> int:
    if not RAW.exists():
        print(f"missing {RAW}; run run.py first", file=sys.stderr)
        return 2
    rows, fields = load_rows(RAW)
    failures: list[str] = []

    missing = REQUIRED - set(fields)
    if missing:
        failures.append(f"missing required CSV fields: {sorted(missing)}")
        print("\n".join(failures), file=sys.stderr)
        return 1
    if len(rows) != 9:
        failures.append(f"expected 9 rows, found {len(rows)}")

    by_case = {(r["scenario"], int(r["threshold"])): r for r in rows}
    if set(by_case) != set(TABLE6):
        failures.append(
            f"case set mismatch: model={sorted(by_case)} table={sorted(TABLE6)}"
        )
        print("\n".join(failures), file=sys.stderr)
        return 1

    # Structural / invariant checks.
    for scenario in ("none", "mild", "severe"):
        cases = [by_case[(scenario, t)] for t in (1, 3, 4)]
        for row in cases:
            if int(float(row["rto_count"])) != 0:
                failures.append(f"{scenario} t={row['threshold']}: rto_count != 0")
            if int(float(row["spurious_segments"])) < 0:
                failures.append(f"{scenario} t={row['threshold']}: negative spurious")
            if f(row, "throughput_mbps") <= 0:
                failures.append(f"{scenario} t={row['threshold']}: non-positive throughput")
            expected_thr = (
                f(row, "delivered_bytes") * 8.0 / f(row, "simulation_s") / 1e6
            )
            if abs(expected_thr - f(row, "throughput_mbps")) > 1e-9:
                failures.append(
                    f"{scenario} t={row['threshold']}: throughput not "
                    "delivered_bytes*8/simulation_s"
                )

    none_rows = [by_case[("none", t)] for t in (1, 3, 4)]
    none_bytes = int(f(none_rows[0], "delivered_bytes"))
    for row in none_rows:
        if not (
            abs(f(row, "throughput_mbps") - f(none_rows[0], "throughput_mbps")) < 1e-9
            and int(f(row, "spurious_segments"))
            == int(f(none_rows[0], "spurious_segments"))
            and int(f(row, "delivered_bytes"))
            == int(f(none_rows[0], "delivered_bytes"))
        ):
            failures.append("no-reorder results differ across thresholds")

    for threshold in (3, 4):
        if int(f(by_case[("mild", threshold)], "spurious_segments")) != 0:
            failures.append(f"mild t={threshold}: expected zero spurious retransmissions")
    if not int(f(by_case[("mild", 1)], "spurious_segments")) > 0:
        failures.append("mild t=1: expected spurious retransmissions")
    if not (
        f(by_case[("mild", 1)], "throughput_mbps")
        < f(by_case[("mild", 3)], "throughput_mbps")
    ):
        failures.append("mild t=1: throughput should be below mild t=3")

    for threshold in (1, 3, 4):
        row = by_case[("severe", threshold)]
        if not int(f(row, "spurious_segments")) > 0:
            failures.append(f"severe t={threshold}: expected spurious retransmissions")
        if not f(row, "throughput_mbps") < f(by_case[("mild", 3)], "throughput_mbps"):
            failures.append(f"severe t={threshold}: throughput should be below mild default")

    # Internal accounting: in this saturated-link model each spurious segment
    # should displace roughly one delivered segment (allow 2 segments for
    # startup/end effects).
    for row in rows:
        scenario, threshold = row["scenario"], int(float(row["threshold"]))
        spurious = int(f(row, "spurious_segments"))
        delivered = int(f(row, "delivered_bytes"))
        expected = none_bytes - spurious * 1500
        if abs(delivered - expected) > 2 * 1500:
            failures.append(
                f"{scenario} t={threshold}: delivered_bytes={delivered} not within "
                f"2 segments of baseline-spurious={expected}"
            )

    # Table 6 comparison (printed; tolerances are deliberately loose).
    print(
        "scenario  thr  model_thr  table_thr   d_thr%   model_sp  table_sp  "
        "d_sp%  model_bytes  table_bytes  d_bytes%"
    )
    for key in sorted(TABLE6, key=lambda k: (("none", "mild", "severe").index(k[0]), k[1])):
        row = by_case[key]
        thr_t, sp_t, rto_t, bytes_t = TABLE6[key]
        thr_m = f(row, "throughput_mbps")
        sp_m = int(f(row, "spurious_segments"))
        bytes_m = int(f(row, "delivered_bytes"))
        d_thr = (thr_m - thr_t) / thr_t * 100.0
        d_sp = 0.0 if sp_t == 0 else (sp_m - sp_t) / sp_t * 100.0
        d_bytes = (bytes_m - bytes_t) / bytes_t * 100.0
        print(
            f"{key[0]:8s} {key[1]:>3d}  {thr_m:9.6f}  {thr_t:9.6f}  {d_thr:+6.2f}  "
            f"{sp_m:8d}  {sp_t:8d}  {d_sp:+6.2f}  {bytes_m:11d}  {bytes_t:11d}  "
            f"{d_bytes:+6.2f}"
        )
        if abs(d_thr) > THR_TOL * 100:
            failures.append(f"{key}: throughput differs from Table 6 by {d_thr:.2f}%")
        if sp_t and abs(d_sp) > SPURIOUS_TOL * 100:
            failures.append(f"{key}: spurious differs from Table 6 by {d_sp:.2f}%")
        if abs(d_bytes) > BYTES_TOL_FRACTION * 100:
            failures.append(f"{key}: delivered_bytes differs from Table 6 by {d_bytes:.2f}%")

    if failures:
        print("\nFAIL:")
        for failure in failures:
            print(f"  - {failure}")
        return 1

    print("\nPASS: 9 cases, invariants, and loose Table 6 tolerances satisfied.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
