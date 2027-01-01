#!/usr/bin/env python3
"""Build and run the full ns-3 TCP/SACK grid for paper Sections 6.2-6.4.

Usage (from rdq-lab root):
    python3 paper/bonus/tcp/run_grid.py

The compiled binary is always placed in /tmp/tcp-sim-build so no binary is
stored in the repository.  Each simulation process is pinned to the last two available CPUs.
"""

from __future__ import annotations

import concurrent.futures
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
NS3 = ROOT / ".venv" / "lib" / "python3.12" / "site-packages" / "ns3"
SRC = HERE / "tcp_sim.cc"
BUILD_DIR = Path("/tmp/tcp-sim-build")
BIN = BUILD_DIR / "tcp_sim"
RAW = HERE / "raw.csv"

HEADER = [
    "section",
    "protocol",
    "scenario",
    "ber",
    "seed",
    "elapsed_s",
    "completed",
    "delivered_bytes",
    "duplicate_bytes",
    "rto_count",
    "recovery_ms",
    "goodput_mbps",
    "efficiency_pct",
    "actual_losses",
    "original_losses",
    "retrans_losses",
    "retransmissions",
    "data_segments_tx",
]

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from experiment_grid import ber_label, load_grid

BERS, SEEDS = load_grid()


def build() -> None:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [
        "g++",
        "-O2",
        "-std=c++20",
        f"-I{NS3}/include",
        str(SRC),
        f"-L{NS3}/lib64",
        f"-Wl,-rpath,{NS3}/lib64",
        "-Wl,--no-as-needed",
        "-lns3.44-internet",
        "-lns3.44-point-to-point",
        "-lns3.44-network",
        "-lns3.44-applications",
        "-lns3.44-core",
        "-Wl,--as-needed",
        "-lpthread",
        "-o",
        str(BIN),
    ]
    print("BUILD:", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def jobs() -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    # 6.2: deterministic single run per protocol/scenario.
    for protocol in ("TCP", "SACK"):
        for scenario in ("no-loss", "data-loss", "retransmission-loss"):
            out.append(
                {
                    "section": "6.2",
                    "protocol": protocol,
                    "scenario": scenario,
                    "ber": "0",
                    "seed": "1",
                }
            )
    # 6.3 and 6.4: 2 protocols x 6 BERs x 5 seeds each.
    for section, scenario in (("6.3", "stream"), ("6.4", "file")):
        for protocol in ("TCP", "SACK"):
            for ber in BERS:
                for seed in SEEDS:
                    out.append(
                        {
                            "section": section,
                            "protocol": protocol,
                            "scenario": scenario,
                            "ber": ber_label(ber),
                            "seed": str(seed),
                        }
                    )
    return out


def run_one(job: dict[str, str]) -> list[str]:
    cmd = [
        "taskset",
        "-c",
        ",".join(map(str, sorted(os.sched_getaffinity(0))[-2:])),
        str(BIN),
        f"--section={job['section']}",
        f"--protocol={job['protocol']}",
        f"--scenario={job['scenario']}",
        f"--ber={job['ber']}",
        f"--seed={job['seed']}",
    ]
    res = subprocess.run(
        cmd,
        check=True,
        text=True,
        capture_output=True,
        timeout=300,
    )
    lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
    if len(lines) != 1:
        raise RuntimeError(f"unexpected output for {job}: {res.stdout!r} {res.stderr!r}")
    fields = lines[0].split(",")
    if len(fields) != len(HEADER):
        raise RuntimeError(f"bad field count for {job}: {lines[0]}")
    return fields


def main() -> int:
    build()
    all_jobs = jobs()
    rows: list[list[str]] = []
    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run_one, j) for j in all_jobs]
        for fut in concurrent.futures.as_completed(futures):
            rows.append(fut.result())
            done += 1
            if done % 10 == 0 or done == len(all_jobs):
                print(f"completed {done}/{len(all_jobs)} runs", flush=True)

    # Stable ordering: section, protocol, scenario, BER (ascending exponent),
    # seed.  (BER strings are normalized for sorting only.)
    def ber_key(row: list[str]) -> float:
        try:
            return float(row[3]) if row[3] else -1.0
        except ValueError:
            return -1.0

    rows.sort(
        key=lambda r: (
            r[0],
            r[1],
            r[2],
            ber_key(r),
            int(r[4]),
        )
    )
    with RAW.open("w", newline="") as f:
        f.write(",".join(HEADER) + "\n")
        for row in rows:
            f.write(",".join(row) + "\n")
    print(f"wrote {RAW} ({len(rows)} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
