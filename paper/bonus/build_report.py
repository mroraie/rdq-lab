#!/usr/bin/env python3
"""Build a self-contained comparative report for the RDQ replication study.

Reads (relative to --data-dir, default: this script's directory):
  tcp/raw.csv
  rdq/raw.csv
  reorder/raw.csv
  reference/paper.csv
  notes.html              (optional intro fragment)

Writes (relative to --output-dir, default: this script's directory):
  report.html
  comparison.csv
  charts/<section>_<metric>.svg

Only the Python standard library is used. Charts are hand-built inline SVG.
No numbers are invented: observations come only from the raw CSV files and
reference values come only from reference/paper.csv.
"""

from __future__ import annotations

import argparse
import csv
import html
import math
import os
import re
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
PAPER_DOI = "https://doi.org/10.3390/electronics15040802"
PAPER_CITE = (
    "A. Albalawi, “An Efficient Receiver-Driven Automatic Repeat Request (RDQ) "
    "for Transport Protocols on the Internet,” Electronics 15(4), 802 (2026)."
)

SECTION_ORDER = ["6.2", "6.3", "6.4", "6.5"]
SECTION_META = {
    "6.2": {
        "title": "6.2 · Baseline evaluation",
        "short": "6.2 Baseline",
        "scope": (
            "Fixed four-segment window, 120 kB file, 2048-byte segments, 10 Mb/s link, "
            "60 ms RTT. Scenarios: no loss, first-segment loss (Fast Retransmit), and loss "
            "of the retransmitted segment (RTO after lost RTX)."
        ),
        "artifacts": "Table 2 · Figure 6",
    },
    "6.3": {
        "title": "6.3 · Reliability and throughput efficiency",
        "short": "6.3 Stream",
        "scope": (
            "Continuous stream, 10 Mb/s link, 48 ms RTT, fixed window equal to the 60 kB BDP "
            "(40 × 1500 B here; paper: ≈41); BER sweep with five independent runs per rate."
        ),
        "artifacts": "Tables 3–4 · Figures 7–9",
    },
    "6.4": {
        "title": "6.4 · Limited-feedback / fixed-file scenario",
        "short": "6.4 File",
        "scope": (
            "Fixed 4000-segment file (1500 bytes/segment), 60 s limit, fixed BDP window, "
            "BER sweep. Completion is reported separately; elapsed time is the simulation end "
            "time including the 60 s cutoff (60 s means the run hit the cap, not that the file "
            "completed), with a completed-only mean noted where relevant. Goodput, delivery, "
            "RTO and efficiency include all runs."
        ),
        "artifacts": "Figures 10–11",
    },
    "6.5": {
        "title": "6.5 · RDQ model validation (reordering sensitivity)",
        "short": "6.5 Reordering",
        "scope": (
            "RDQ only. Fast Retransmit threshold 1 = aggressive, 3 = default, 4 = conservative; "
            "network reordering none (0), mild (2), severe (4)."
        ),
        "artifacts": "Table 6",
    },
}

# Expected metrics per section, in paper order. Extras referenced by paper.csv
# are appended automatically.
SECTION_METRICS = {
    "6.2": ["recovery_ms", "spurious_bytes", "efficiency_pct", "elapsed_s"],
    "6.3": [
        "goodput_mbps",
        "efficiency_pct",
        "rto_count",
        "spurious_segments",
        "delivered_bytes",
        "duplicate_bytes",
    ],
    "6.4": [
        "goodput_mbps",
        "elapsed_s",
        "rto_count",
        "delivered_bytes",
        "duplicate_bytes",
        "completion_pct",
    ],
    "6.5": ["throughput_mbps", "spurious_segments", "rto_count", "delivered_bytes"],
}

# metric -> (label, unit, displayed decimals, additive?)
METRIC_META = {
    "recovery_ms": ("Recovery delay", "ms", 1, False),
    "elapsed_s": ("Elapsed time", "s", 3, False),
    "goodput_mbps": ("Goodput", "Mbps", 5, False),
    "throughput_mbps": ("Throughput", "Mbps", 6, False),
    "efficiency_pct": ("Efficiency", "%", 5, False),
    "rto_count": ("RTO count", "events", 1, True),
    "spurious_segments": ("Spurious retransmissions", "segments", 1, True),
    "spurious_bytes": ("Spurious retransmission bytes", "", 0, True),
    "delivered_bytes": ("Delivered (original) bytes", "", 0, False),
    "duplicate_bytes": ("Duplicate bytes", "", 0, True),
    "total_bytes": ("Total bytes received", "", 0, False),
    "completion_pct": ("File completion", "% of runs", 1, False),
    "completion_count": ("Completed runs", "runs", 0, False),
    "received_bytes_share_pct": ("Received-bytes share (Fig. 9 composition)", "%", 1, False),
}

# Totals are shown (Σ column) for metrics the paper explicitly totals or for
# duplicate byte accounting. Other additive values can still be compared to a
# summed reference when paper.csv/source identifies a total.
SHOW_TOTAL_METRICS = {"rto_count", "spurious_segments", "spurious_bytes", "duplicate_bytes"}

ARTIFACTS = [
    ("Table 2", "6.2", ["recovery_ms", "spurious_bytes", "efficiency_pct", "elapsed_s"]),
    ("Figure 6", "6.2", ["recovery_ms", "spurious_bytes", "efficiency_pct", "elapsed_s"]),
    ("Table 3", "6.3", ["goodput_mbps"]),
    ("Figure 7", "6.3", ["goodput_mbps"]),
    ("Table 4", "6.3", ["efficiency_pct"]),
    ("Figure 8", "6.3", ["rto_count", "spurious_segments"]),
    ("Figure 9", "6.3", ["received_bytes_share_pct"]),
    ("Figure 10", "6.4", ["goodput_mbps", "elapsed_s"]),
    ("Figure 11", "6.4", ["rto_count", "delivered_bytes", "duplicate_bytes"]),
    ("Table 6", "6.5", ["throughput_mbps", "spurious_segments", "rto_count", "delivered_bytes"]),
]

METRIC_ARTIFACTS = {
    ("6.2", "recovery_ms"): "Table 2 · Fig. 6",
    ("6.2", "spurious_bytes"): "Table 2 · Fig. 6",
    ("6.2", "efficiency_pct"): "Table 2 · Fig. 6",
    ("6.2", "elapsed_s"): "Table 2 · Fig. 6",
    ("6.3", "goodput_mbps"): "Table 3 · Fig. 7",
    ("6.3", "efficiency_pct"): "Table 4",
    ("6.3", "rto_count"): "Fig. 8 · agg. ambiguous",
    ("6.3", "spurious_segments"): "Fig. 8 · agg. ambiguous",
    ("6.3", "received_bytes_share_pct"): "Fig. 9",
    ("6.3", "delivered_bytes"): "Fig. 9 (share input)",
    ("6.3", "duplicate_bytes"): "raw only (not in Fig. 9)",
    ("6.4", "goodput_mbps"): "Fig. 10",
    ("6.4", "elapsed_s"): "Fig. 10 (60 s cap)",
    ("6.4", "rto_count"): "Fig. 11",
    ("6.4", "delivered_bytes"): "Fig. 11",
    ("6.4", "duplicate_bytes"): "Fig. 11",
    ("6.4", "completion_pct"): "§6.4 text · Fig. 11",
    ("6.5", "throughput_mbps"): "Table 6",
    ("6.5", "spurious_segments"): "Table 6",
    ("6.5", "rto_count"): "Table 6",
    ("6.5", "delivered_bytes"): "Table 6",
}

PROTOCOL_ORDER = ["RDQ", "SACK", "TCP"]
PROTOCOL_COLORS = {"RDQ": "#0b7a53", "SACK": "#1d4ed8", "TCP": "#c2410c"}
SCENARIO_COLORS = {"none": "#1d4ed8", "mild": "#b45309", "severe": "#b91c1c"}
FALLBACK_COLORS = ["#6d28d9", "#0f766e", "#be123c", "#4d7c0f", "#0369a1", "#92400e"]
SHAPES = ["circle", "square", "triangle", "diamond", "hexagon"]

IGNORED_RAW_COLUMNS = {
    "section",
    "protocol",
    "scenario",
    "ber",
    "seed",
    "completed",
    "threshold",
    "case",
    "error",
    "sha256",
    "drop_positions",
    "chunks",
    "payload_bytes",
    "sampled_drops",
    "device_drops_data",
    "device_drops_data",
    "device_drops_snack",
    "drops_confirmed",
    "byte_equal",
    "order_retries",
    "timeout_retries",
    "total_retries",
    "duplicates_ignored",
    "corrupted_ignored",
    "rate_percent",
    "notes",
    "note",
}

UNIT_LABELS = {
    "recovery_ms": "ms",
    "elapsed_s": "s",
    "goodput_mbps": "Mbps",
    "throughput_mbps": "Mbps",
    "efficiency_pct": "%",
    "rto_count": "count",
    "spurious_segments": "segments",
    "spurious_bytes": "bytes",
    "delivered_bytes": "bytes",
    "duplicate_bytes": "bytes",
    "total_bytes": "bytes",
    "completion_pct": "%",
    "completion_count": "count",
    "received_bytes_share_pct": "%",
}


# --------------------------------------------------------------------------- #
# Small parsing / formatting helpers
# --------------------------------------------------------------------------- #


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("\ufeff", "").strip()


def esc(value: Any) -> str:
    return html.escape(clean_text(value), quote=True)


def safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    s = clean_text(value)
    if not s:
        return None
    s = s.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    s = s.replace("\u00a0", " ")
    s = s.replace("%", "")
    s = s.replace(",", "")
    s = re.sub(r"\s+", "", s)
    if s.lower() in {"na", "n/a", "nan", "none", "null", "-", "–", "—", "?", "unknown"}:
        return None
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    try:
        f = float(s)
    except ValueError:
        return None
    return f if math.isfinite(f) else None


_SUPERSCRIPT_MAP = str.maketrans(
    {
        "⁻": "-",
        "⁰": "0",
        "¹": "1",
        "²": "2",
        "³": "3",
        "⁴": "4",
        "⁵": "5",
        "⁶": "6",
        "⁷": "7",
        "⁸": "8",
        "⁹": "9",
    }
)
_SUPERSCRIPT_REV = {
    "-": "⁻",
    "0": "⁰",
    "1": "¹",
    "2": "²",
    "3": "³",
    "4": "⁴",
    "5": "⁵",
    "6": "⁶",
    "7": "⁷",
    "8": "⁸",
    "9": "⁹",
}


def super_number(n: int) -> str:
    return "".join(_SUPERSCRIPT_REV.get(ch, ch) for ch in str(n))


def parse_ber(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        f = float(value)
        return f if math.isfinite(f) else None
    s = clean_text(value).translate(_SUPERSCRIPT_MAP)
    if not s:
        return None
    s = s.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    s = s.replace("×", "x").replace("·", "x").replace("\u00d7", "x")
    s = s.replace("\u00a0", " ")
    s = s.replace(",", "")
    # "m x 10^e" or "m x 10e"
    m = re.match(
        r"^\s*([0-9]*\.?[0-9]+)\s*[x*]\s*10\s*\^?\s*\(?\s*([+-]?\d+)\s*\)?\s*$",
        s,
        re.I,
    )
    if m:
        return float(m.group(1)) * (10.0 ** int(m.group(2)))
    # "10^e" or "10e" or "10-e"
    m = re.match(r"^\s*10\s*\^?\s*\(?\s*([+-]?\d+)\s*\)?\s*$", s, re.I)
    if m:
        return 10.0 ** int(m.group(1))
    f = safe_float(s)
    if f is None:
        return None
    return float(f"{f:.12g}")


def format_ber(value: Optional[float]) -> str:
    if value is None:
        return "unknown"
    if value == 0:
        return "0"
    try:
        exp = int(round(math.log10(value)))
    except (ValueError, OverflowError):
        return f"{value:.4g}"
    if value > 0 and abs(value - (10.0 ** exp)) <= 1e-9 * (10.0 ** exp):
        return f"10{super_number(exp)}"
    exp2 = int(math.floor(math.log10(abs(value))))
    mant = value / (10.0 ** exp2)
    mant_s = f"{mant:.2f}".rstrip("0").rstrip(".")
    return f"{mant_s}×10{super_number(exp2)}"


def ber_plain(value: Optional[float]) -> str:
    if value is None:
        return ""
    return f"{value:.12g}"


def normalize_section(value: Any) -> str:
    s = clean_text(value).lower()
    if not s:
        return ""
    m = re.search(r"6\s*\.\s*([2-5])(?:\b|\.)", s)
    if m:
        return f"6.{m.group(1)}"
    m = re.search(r"\b([2-5])\b", s)
    if m and "6" in s:
        return f"6.{m.group(1)}"
    return ""


def infer_section_from_raw_scenario(value: Any) -> str:
    s = re.sub(r"[^a-z0-9]+", " ", clean_text(value).lower()).strip()
    if not s:
        return ""
    if "stream" in s or "infinite" in s:
        return "6.3"
    if "file" in s or "limited" in s or "tail" in s:
        return "6.4"
    if any(k in s for k in ("reorder", "mild", "severe")):
        return "6.5"
    if any(
        k in s
        for k in (
            "no loss",
            "fast retransmit",
            "lost rtx",
            "rto after",
            "retransmission loss",
            "retransmission-loss",
            "first segment",
            "data loss",
            "data-loss",
        )
    ):
        return "6.2"
    return ""


def normalize_protocol(value: Any) -> str:
    s = clean_text(value).upper()
    s = re.sub(r"[^A-Z0-9]+", " ", s).strip()
    if not s:
        return ""
    if "RDQ" in s or "RECEIVER DRIVEN" in s:
        return "RDQ"
    if "SACK" in s:
        return "SACK"
    if "TCP" in s or "NEWRENO" in s or "RENO" in s:
        return "TCP"
    return s


def normalize_scenario(value: Any, section: str) -> str:
    s = clean_text(value).lower()
    if not s:
        if section == "6.3":
            return "stream"
        if section == "6.4":
            return "file"
        return ""
    s = s.replace("\u2013", "-").replace("\u2014", "-")
    compact = re.sub(r"[^a-z0-9]+", " ", s).strip()
    compact = re.sub(r"\s+", " ", compact)
    if section == "6.5":
        if compact in {
            "none",
            "no reorder",
            "no reordering",
            "no re order",
            "no reordering events",
            "no packet reordering",
            "baseline",
            "0",
        }:
            return "none"
        if "mild" in compact:
            return "mild"
        if "severe" in compact:
            return "severe"
    if section == "6.2":
        if compact in {
            "no loss",
            "no loss baseline",
            "no packet loss",
            "baseline",
            "none",
            "noloss",
            "lossless",
            "no drop",
            "no damage",
        }:
            return "no-loss"
        if (
            "fast" in compact
            or compact
            in {
                "data loss",
                "first segment loss",
                "first segment in the first window",
                "loss of the first segment",
                "loss of first segment",
                "drop first segment",
                "first window loss",
            }
        ):
            return "data-loss"
        if (
            ("retrans" in compact and "loss" in compact)
            or ("rto" in compact and ("rtx" in compact or "lost" in compact or "retrans" in compact))
            or compact in {"retransmission loss", "retransmission-loss", "rtx loss", "lost rtx"}
            or "retransmitted" in compact and "loss" in compact
            or "retransmitted copy" in compact
        ):
            return "retransmission-loss"
    if section in {"6.3", "6.4"}:
        if "stream" in compact or "infinite" in compact or "continuous" in compact:
            return "stream"
        if (
            "file" in compact
            or "limited" in compact
            or "tail" in compact
            or "fixed size" in compact
        ):
            return "file"
    if compact in {"none", "no reorder", "no reordering"}:
        return "none"
    if compact in {"mild", "severe"}:
        return compact
    if compact in {"stream", "file"}:
        return compact
    if compact in {"no-loss", "no loss", "noloss"}:
        return "no-loss"
    slug = re.sub(r"[^a-z0-9]+", "-", compact).strip("-")
    return slug or "unknown"


def scenario_display(scenario: str) -> str:
    return {
        "no-loss": "No loss",
        "data-loss": "Fast retransmit (data loss)",
        "retransmission-loss": "RTO after lost retransmission",
        "stream": "Infinite stream",
        "file": "Fixed file",
        "none": "No reorder",
        "mild": "Mild reordering",
        "severe": "Severe reordering",
        "unknown": "Unknown",
    }.get(scenario, scenario.replace("-", " ").title() if scenario else "Unknown")


def normalize_threshold(value: Any) -> str:
    s = clean_text(value).lower()
    if not s:
        return ""
    s = re.sub(r"[^a-z0-9.=]+", " ", s).strip()
    # Prefer an explicit SNACK.OOO / threshold number when present.
    m = re.search(r"(?:threshold|snack\.?ooo|ooo)\s*(?:of|=|:)?\s*([0-9]+)", s)
    if not m:
        m = re.search(r"=\s*([0-9]+)", s)
    if not m:
        m = re.search(r"\b([0-9]+)\b", s)
    if m:
        n = int(m.group(1))
        return str(n)
    if "aggressive" in s or re.search(r"\bagg\b", s):
        return "1"
    if "conservative" in s or re.search(r"\bcons\b", s):
        return "4"
    if "default" in s or re.search(r"\bdef\b", s):
        return "3"
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-") or "unknown"


def threshold_display(threshold: str) -> str:
    return {
        "1": "aggressive (1)",
        "3": "default (3)",
        "4": "conservative (4)",
    }.get(threshold, f"threshold {threshold}" if threshold else "threshold unknown")


def parse_completed(value: Any) -> Optional[bool]:
    s = clean_text(value).lower()
    if not s:
        return None
    if s in {"true", "t", "yes", "y", "1", "1.0", "complete", "completed", "success", "ok", "pass"}:
        return True
    if s in {"false", "f", "no", "n", "0", "0.0", "incomplete", "failed", "fail", "timeout", "no"}:
        return False
    return None


def canonical_metric(section: str, raw: Any) -> tuple[str, Optional[str]]:
    """Return (canonical metric name, aggregation hint from metric name)."""
    s = clean_text(raw).lower()
    s = s.replace("%", " pct ").replace("(", " ").replace(")", " ")
    s = s.replace("/", " ")
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    if not s:
        return "", None
    agg: Optional[str] = None
    if s.endswith("_total") and s not in {"total_bytes"}:
        agg = "sum"
        s = s[:-6]
    elif s.startswith("sum_") and s not in {"sum_bytes"}:
        agg = "sum"
        s = s[4:]
    elif s.endswith("_sum"):
        agg = "sum"
        s = s[:-4]

    direct = {
        "recovery_ms": "recovery_ms",
        "recovery": "recovery_ms",
        "recovery_delay": "recovery_ms",
        "recovery_delay_ms": "recovery_ms",
        "recovery_time_ms": "recovery_ms",
        "recovery_time": "recovery_ms",
        "delay_ms": "recovery_ms",
        "delay": "recovery_ms",
        "elapsed_s": "elapsed_s",
        "elapsed": "elapsed_s",
        "time_s": "elapsed_s",
        "completion_s": "elapsed_s",
        "completion_time_s": "elapsed_s",
        "completion_time": "elapsed_s",
        "completion": "elapsed_s",
        "download_time_s": "elapsed_s",
        "download_time": "elapsed_s",
        "download_s": "elapsed_s",
        "simulation_end_s": "elapsed_s",
        "simulation_end_time_s": "elapsed_s",
        "simulation_end_time": "elapsed_s",
        "simulation_end": "elapsed_s",
        "end_time_s": "elapsed_s",
        "goodput_mbps": "goodput_mbps",
        "goodput": "goodput_mbps",
        "goodput_mbps_mean": "goodput_mbps",
        "throughput_mbps": "throughput_mbps",
        "throughput": "throughput_mbps",
        "throughput_mbps_mean": "throughput_mbps",
        "efficiency_pct": "efficiency_pct",
        "efficiency": "efficiency_pct",
        "efficiency_percent": "efficiency_pct",
        "efficiency_percentage": "efficiency_pct",
        "efficiency_pct_bytes": "efficiency_pct",
        "rto_count": "rto_count",
        "rto": "rto_count",
        "rto_events": "rto_count",
        "rto_num": "rto_count",
        "rto_number": "rto_count",
        "rto_count_number": "rto_count",
        "spurious_segments": "spurious_segments",
        "spurious_segment": "spurious_segments",
        "spurious_retx_segments": "spurious_segments",
        "spurious_retransmissions": "spurious_segments",
        "spurious_retransmission_segments": "spurious_segments",
        "spurious_retransmissions_segments": "spurious_segments",
        "spurious_retx_seg": "spurious_segments",
        "spurious_retx": None,  # context dependent
        "spurious_retransmission": None,
        "spurious_retransmissions_count": "spurious_segments",
        "spurious_bytes": "spurious_bytes",
        "spurious_retx_bytes": "spurious_bytes",
        "spurious_retransmission_bytes": "spurious_bytes",
        "spurious_retransmissions_bytes": "spurious_bytes",
        "spurious_retx_byte": "spurious_bytes",
        "duplicate_bytes": "duplicate_bytes",
        "duplicate_byte": "duplicate_bytes",
        "dup_bytes": "duplicate_bytes",
        "duplicates_bytes": "duplicate_bytes",
        "duplicate_bytes_received": "duplicate_bytes",
        "spurious_duplicate_bytes": "duplicate_bytes",
        "delivered_bytes": "delivered_bytes",
        "delivered_byte": "delivered_bytes",
        "delivered": "delivered_bytes",
        "original_bytes": "delivered_bytes",
        "original_byte": "delivered_bytes",
        "original_bytes_received": "delivered_bytes",
        "original": "delivered_bytes",
        "unique_bytes": "delivered_bytes",
        "bytes_received": "delivered_bytes",
        "byte_received": "delivered_bytes",
        "bytes_received_original": "delivered_bytes",
        "bytes_received_in_order": "delivered_bytes",
        "delivered_bytes_in_order": "delivered_bytes",
        "in_order_bytes": "delivered_bytes",
        "total_bytes": "total_bytes",
        "total_bytes_received": "total_bytes",
        "bytes_total": "total_bytes",
        "completion_pct": "completion_pct",
        "completion_percent": "completion_pct",
        "completion_rate": "completion_pct",
        "completion_rate_pct": "completion_pct",
        "file_completion": "completion_pct",
        "file_completion_pct": "completion_pct",
        "file_completion_rate": "completion_pct",
        "completed_pct": "completion_pct",
        "completed_percent": "completion_pct",
        "completion_count": "completion_count",
        "completed_count": "completion_count",
        "completed_runs": "completion_count",
        "completed": "completion_count",
        "file_completion_count": "completion_count",
        "files_completed": "completion_count",
        "completion_run_count": "completion_count",
    }
    if s in direct:
        val = direct[s]
        if val is None:
            if section == "6.2":
                return "spurious_bytes", agg
            return "spurious_segments", agg
        # Section 6.2's "Spurious Retx (bytes)" is the duplicate-byte accounting.
        if section == "6.2" and val == "duplicate_bytes":
            return "spurious_bytes", agg
        return val, agg
    # metric names with unit suffix remnants
    s2 = re.sub(r"_(ms|s|sec|seconds|mbps|pct|percent|bytes|byte|segments|segment|count)$", "", s)
    if s2 != s and s2 in direct and direct[s2] is not None:
        val = direct[s2]
        if section == "6.2" and val == "duplicate_bytes":
            return "spurious_bytes", agg
        return val, agg
    # Unknown metric: keep a stable slug so a reference row is never dropped.
    slug = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return slug, agg


def metric_meta(metric: str) -> tuple[str, str, int, bool]:
    if metric in METRIC_META:
        return METRIC_META[metric]
    low = metric.lower()
    suffix_unit = [
        ("_pct", "%", 2),
        ("_ms", "ms", 1),
        ("_mbps", "Mbps", 5),
        ("_bytes", "bytes", 0),
        ("_segments", "segments", 1),
        ("_count", "count", 1),
        ("_s", "s", 3),
    ]
    for suffix, unit, dec in suffix_unit:
        if low.endswith(suffix):
            base = low[: -len(suffix)]
            label = base.replace("_", " ").title() or metric
            return (label, unit, dec, False)
    return (metric.replace("_", " ").title(), "", 4, False)


def metric_label(metric: str, section: str = "") -> str:
    label, unit, _, _ = metric_meta(metric)
    if section == "6.5" and metric == "throughput_mbps":
        return "Throughput"
    if section == "6.4" and metric == "elapsed_s":
        return "Simulation end time (60 s cap)"
    if metric == "delivered_bytes":
        return "Delivered (original) bytes"
    return label


def metric_unit(metric: str, section: str = "") -> str:
    _, unit, _, _ = metric_meta(metric)
    if metric == "elapsed_s":
        return "s"
    if metric == "completion_pct":
        return "%"
    return unit


def is_additive(metric: str) -> bool:
    return metric_meta(metric)[3]


def trim_float(x: float, decimals: int) -> str:
    if x is None:
        return "—"
    if not math.isfinite(x):
        return "—"
    s = f"{x:.{decimals}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    if s in {"-0", ""}:
        s = "0"
    return s


def fmt_obs(x: Optional[float], metric: str) -> str:
    if x is None:
        return "—"
    if metric in {"delivered_bytes", "duplicate_bytes", "spurious_bytes", "total_bytes"}:
        if abs(x - round(x)) < 1e-6:
            return f"{int(round(x)):,}"
        return f"{x:,.1f}"
    dec = metric_meta(metric)[2]
    return trim_float(x, dec)


def fmt_signed(x: Optional[float], metric: str) -> str:
    if x is None:
        return "—"
    if abs(x) < 1e-12:
        x = 0.0
    if metric in {"delivered_bytes", "duplicate_bytes", "spurious_bytes", "total_bytes"}:
        s = f"{abs(x):,.0f}" if abs(x) >= 1 else f"{abs(x):.3g}"
        prefix = "+" if x > 0 else ("-" if x < 0 else "")
        return prefix + s
    ax = abs(x)
    if ax < 0.001:
        s = f"{ax:.6f}".rstrip("0").rstrip(".")
    elif ax < 100:
        s = f"{ax:.4f}".rstrip("0").rstrip(".")
    else:
        s = f"{ax:.4g}"
    if s in {"0", ""}:
        s = "0"
    prefix = "+" if x > 0 else ("-" if x < 0 else "")
    return prefix + s


def fmt_rel(diff: Optional[float], ref: Optional[float]) -> str:
    if diff is None or ref is None:
        return "—"
    if abs(ref) < 1e-15:
        return "n/a (ref=0)"
    rel = diff / abs(ref) * 100.0
    if abs(rel) < 0.001 and rel != 0:
        s = f"{rel:.2e}%"
    else:
        s = f"{rel:.2f}%"
    if rel > 0:
        s = "+" + s
    return s


def fmt_axis(v: float) -> str:
    if v == 0:
        return "0"
    av = abs(v)
    if av >= 1e9:
        return f"{v / 1e9:.3g}B"
    if av >= 1e6:
        return f"{v / 1e6:.3g}M"
    if av >= 1e4:
        return f"{v / 1e3:.3g}k"
    if av >= 1000:
        return f"{v:,.0f}"
    s = f"{v:.4g}"
    return s


def bool_str(v: Optional[bool]) -> str:
    if v is None:
        return ""
    return "true" if v else "false"


# --------------------------------------------------------------------------- #
# Input loading
# --------------------------------------------------------------------------- #


@dataclass
class ObsRecord:
    section: str
    protocol: str
    scenario: str
    ber: Optional[float]
    threshold: str
    seed: str
    completed: Optional[bool]
    metrics: dict[str, float]
    source_file: str
    notes: dict[str, str] = field(default_factory=dict)


@dataclass
class RefRecord:
    section: str
    metric: str
    protocol: str
    scenario: str
    ber: Optional[float]
    threshold: str
    value: float
    value_raw: str
    sd: Optional[float]
    sd_raw: str
    source: str
    quality: str
    aggregation: str = "mean"
    notes: dict[str, str] = field(default_factory=dict)


@dataclass
class MetricStat:
    mean: float
    sd: Optional[float]
    n: int
    total: float


@dataclass
class ObsGroup:
    section: str
    protocol: str
    scenario: str
    ber: Optional[float]
    threshold: str
    records: list[ObsRecord]
    n_runs: int
    n_completed: int
    completed_known: bool
    metrics: dict[str, MetricStat] = field(default_factory=dict)
    metric_notes: dict[str, str] = field(default_factory=dict)


def read_csv_rows(path: Path, warnings: list[str]) -> tuple[list[dict[str, str]], bool]:
    if not path.exists():
        warnings.append(f"Missing input file: {path}")
        return [], False
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames is None:
                warnings.append(f"Empty CSV: {path}")
                return [], True
            rows: list[dict[str, str]] = []
            for raw in reader:
                if raw is None:
                    continue
                row = {}
                for k, v in raw.items():
                    if k is None:
                        continue
                    key = clean_text(k).strip().lower()
                    if not key:
                        continue
                    row[key] = "" if v is None else clean_text(v)
                if any(row.values()):
                    rows.append(row)
            return rows, True
    except Exception as exc:  # keep report generation resilient
        warnings.append(f"Could not read {path}: {exc}")
        return [], False


def value_and_sd_from_row(row: dict[str, str]) -> tuple[Optional[float], str, Optional[float], str]:
    val_raw = clean_text(row.get("value"))
    sd_raw = clean_text(row.get("sd"))
    if not sd_raw and "±" in val_raw:
        parts = val_raw.split("±", 1)
        val_raw, sd_raw = parts[0].strip(), parts[1].strip()
    val = safe_float(val_raw)
    sd = safe_float(sd_raw)
    return val, val_raw, sd, sd_raw


def load_observed(data_dir: Path, warnings: list[str]) -> tuple[list[ObsRecord], dict[str, int], list[tuple[str, bool]]]:
    specs = [
        ("tcp/raw.csv", None, None, "TCP"),
        ("rdq/raw.csv", None, None, "RDQ"),
        ("reorder/raw.csv", None, "6.5", "RDQ"),
    ]
    records: list[ObsRecord] = []
    counts: dict[str, int] = {}
    files_info: list[tuple[str, bool]] = []
    for rel, _unused, forced_section, default_protocol in specs:
        path = data_dir / rel
        rows, ok = read_csv_rows(path, warnings)
        files_info.append((rel, ok and path.exists()))
        valid_count = 0
        for idx, row in enumerate(rows):
            section = normalize_section(row.get("section")) or forced_section or infer_section_from_raw_scenario(row.get("scenario"))
            if section not in SECTION_ORDER:
                warnings.append(f"{rel}: skipped row {idx + 2}: unrecognised section {row.get('section')!r}")
                continue
            scenario = normalize_scenario(row.get("scenario"), section)
            if not scenario and forced_section != "6.5":
                scenario = normalize_scenario("", section)
            proto = normalize_protocol(row.get("protocol")) or default_protocol
            if forced_section == "6.5":
                proto = "RDQ" if not proto else proto
            if not proto:
                proto = "UNKNOWN"
            ber = parse_ber(row.get("ber"))
            threshold = normalize_threshold(row.get("threshold")) if section == "6.5" else ""
            if section == "6.5" and not threshold:
                threshold = ""
            completed = parse_completed(row.get("completed"))
            metrics: dict[str, float] = {}
            metric_notes: dict[str, str] = {}
            for header, raw_val in row.items():
                if header in IGNORED_RAW_COLUMNS or header.startswith("_"):
                    continue
                val = safe_float(raw_val)
                if val is None:
                    continue
                metric, _agg = canonical_metric(section, header)
                if not metric or metric in {"seed"}:
                    continue
                if metric == "completion_pct" or metric == "completion_count":
                    # derived from the completed flag, never trusted from a raw column
                    continue
                if metric in metrics:
                    # Prefer the explicitly named metric over contextual aliases.
                    if "spurious" in header and "spurious" not in (metric_notes.get("__preferred__", "")):
                        metrics[metric] = val
                        metric_notes["__preferred__"] = header
                    continue
                metrics[metric] = val
                if metric == "spurious_bytes" and "duplicate" in header:
                    metric_notes[metric] = "spurious retransmission bytes mapped from duplicate_bytes"
            # total bytes is a transparent sum of the two received-byte columns
            if "total_bytes" not in metrics and "delivered_bytes" in metrics and "duplicate_bytes" in metrics:
                metrics["total_bytes"] = metrics["delivered_bytes"] + metrics["duplicate_bytes"]
                metric_notes["total_bytes"] = "delivered_bytes + duplicate_bytes"
            seed = clean_text(row.get("seed"))
            records.append(
                ObsRecord(
                    section=section,
                    protocol=proto,
                    scenario=scenario,
                    ber=ber,
                    threshold=threshold,
                    seed=seed,
                    completed=completed,
                    metrics=metrics,
                    source_file=rel,
                    notes=metric_notes,
                )
            )
            valid_count += 1
        counts[rel] = len(rows)
    augment_derived_metrics(records, warnings)
    return records, counts, files_info


def augment_derived_metrics(records: list[ObsRecord], warnings: list[str]) -> None:
    """Add clearly-labelled derived observations without changing raw inputs.

    - §6.3 received_bytes_share_pct: per-seed 100 × delivered_bytes / Σ delivered_bytes
      across RDQ, SACK and TCP at the same BER and seed (zero denominator undefined).
    - §6.3 spurious_segments: actual count if present, otherwise duplicate_bytes / full
      payload size (1500 B).  tcp/tcp_sim.cc sets SegmentSize=1500 and the §6.2
      no-loss run sends 60 segments for 122,880 B, confirming 2048 B payload for that
      SectionSize and therefore 1500 B payload (not header-subtracted) here; RDQ
      mss_bytes is also 1500.
    - §6.3 efficiency_pct: when raw efficiency is blank because no bytes arrived,
      show the paper's 0% display convention while explicitly marking 0/0 undefined.
    """
    delivered_by_ber_seed: dict[tuple[Optional[float], str], dict[str, float]] = defaultdict(dict)
    for rec in records:
        if rec.section == "6.3" and rec.scenario == "stream" and rec.seed:
            if "delivered_bytes" in rec.metrics:
                delivered_by_ber_seed[(rec.ber, rec.seed)][rec.protocol] = float(
                    rec.metrics["delivered_bytes"]
                )
    for rec in records:
        if rec.section != "6.3":
            continue
        # Figure 8 spurious retransmission segments: use actual count when supplied.
        if "spurious_segments" not in rec.metrics and "duplicate_bytes" in rec.metrics:
            payload = 1500.0
            rec.metrics["spurious_segments"] = float(rec.metrics["duplicate_bytes"]) / payload
            if rec.protocol == "RDQ":
                rec.notes["spurious_segments"] = (
                    "approximate: duplicate_bytes / 1500 B RDQ payload (mss_bytes=1500); "
                    "no explicit per-segment count in raw input"
                )
            else:
                rec.notes["spurious_segments"] = (
                    "approximate: duplicate_bytes / 1500 B TCP/SACK payload "
                    "(tcp_sim.cc SegmentSize=1500, payload not header-subtracted); "
                    "no explicit per-segment count in raw input"
                )
        # Figure 9 composition share, derived per seed over all three protocols.
        if "received_bytes_share_pct" not in rec.metrics and rec.seed:
            bucket = delivered_by_ber_seed.get((rec.ber, rec.seed), {})
            total = sum(bucket.values())
            if total > 0 and "delivered_bytes" in rec.metrics:
                rec.metrics["received_bytes_share_pct"] = (
                    100.0 * float(rec.metrics["delivered_bytes"]) / total
                )
                rec.notes["received_bytes_share_pct"] = (
                    "derived per seed: 100 × delivered_bytes / Σ delivered_bytes across "
                    "RDQ, SACK and TCP at the same BER and seed; composition share, not "
                    "a per-protocol delivery ratio"
                )
            elif total <= 0:
                rec.notes["received_bytes_share_pct"] = (
                    "undefined at this BER/seed: zero total delivered bytes across "
                    "RDQ, SACK and TCP (0/0 share has no meaning)"
                )
        # Paper Table 4 zero-display convention for §6.3 efficiency.
        if "efficiency_pct" not in rec.metrics:
            delivered = float(rec.metrics.get("delivered_bytes", 0.0))
            duplicate = float(rec.metrics.get("duplicate_bytes", 0.0))
            if delivered == 0.0 and duplicate == 0.0:
                rec.metrics["efficiency_pct"] = 0.0
                rec.notes["efficiency_pct"] = (
                    "paper zero-display convention: 0% shown when no bytes were delivered; "
                    "physically undefined (0/0: delivered=0, duplicate=0)"
                )


def quality_rank(q: str) -> int:
    s = clean_text(q).lower()
    if not s:
        return 1
    if any(k in s for k in ("digit", "approx", "estimat", "read from", "read off", "plot", "chart")):
        return 2
    if any(k in s for k in ("table", "report", "exact", "published", "paper", "text", "verbatim")):
        return 3
    return 2


def quality_short(q: str) -> str:
    s = clean_text(q)
    if not s:
        return "unspec."
    low = s.lower()
    if any(k in low for k in ("digit", "approx", "estimat", "read from", "plot", "chart")):
        if "approx" in low and "digit" not in low:
            return s[:14]
        return "digitized"
    if any(k in low for k in ("table", "report", "exact", "published", "paper", "text")):
        return "reported"
    return s[:14]


def is_digitized_quality(q: str) -> bool:
    s = clean_text(q).lower()
    return any(k in s for k in ("digit", "approx", "estimat", "read from", "read off", "plot", "chart"))


def load_reference(data_dir: Path, warnings: list[str]) -> tuple[list[RefRecord], dict[str, int], bool]:
    path = data_dir / "reference" / "paper.csv"
    rows, ok = read_csv_rows(path, warnings)
    records: list[RefRecord] = []
    skipped_values = 0
    for idx, row in enumerate(rows):
        metric_raw = row.get("metric", "")
        if not clean_text(metric_raw):
            continue
        section = normalize_section(row.get("section"))
        if not section:
            infer = infer_section_from_raw_scenario(row.get("scenario"))
            section = infer
        if section not in SECTION_ORDER:
            if clean_text(row.get("section")) or clean_text(metric_raw):
                warnings.append(f"reference/paper.csv: skipped row {idx + 2}: unrecognised section {row.get('section')!r}")
            continue
        metric, agg_hint = canonical_metric(section, metric_raw)
        if not metric:
            continue
        val, val_raw, sd, sd_raw = value_and_sd_from_row(row)
        if val is None:
            skipped_values += 1
            continue
        proto = normalize_protocol(row.get("protocol"))
        if not proto and section == "6.5":
            proto = "RDQ"
        if not proto:
            proto = "UNKNOWN"
        scenario = normalize_scenario(row.get("scenario"), section)
        if not scenario and section == "6.5":
            scenario = ""
        ber = parse_ber(row.get("ber"))
        threshold = normalize_threshold(row.get("threshold")) if section == "6.5" else ""
        source = clean_text(row.get("source"))
        quality = clean_text(row.get("quality"))
        agg_explicit = clean_text(row.get("aggregation") or row.get("agg") or row.get("stat")).lower()
        aggregation = "mean"
        if agg_hint == "sum":
            aggregation = "sum"
        agg_explicit_given = False
        if agg_explicit:
            if agg_explicit in {"sum", "total", "summed"}:
                aggregation = "sum"
                agg_explicit_given = True
            elif agg_explicit in {"mean", "avg", "average", "per_run"}:
                aggregation = "mean"
                agg_explicit_given = True
        src_low = source.lower()
        q_low = quality.lower()
        if is_additive(metric):
            if any(k in src_low for k in ("fig. 8", "fig 8", "figure 8")) and metric in {
                "rto_count",
                "spurious_segments",
                "spurious_bytes",
            }:
                # Figure 8's caption says "sum", but the digitized bar values carry
                # decimals (e.g. 10.4, 283.8, 412.2, 0.2) that imply per-run means
                # across five seeds.  Keep the assumption explicit and ambiguous;
                # the report shows both observed mean and Σ total.
                aggregation = "ambiguous"
            if (
                any(k in src_low or k in q_low for k in ("sum", "total", "cumulative"))
                and not agg_explicit_given
                and aggregation != "ambiguous"
            ):
                aggregation = "sum"
        if metric == "completion_pct" or metric == "completion_count":
            pass
        records.append(
            RefRecord(
                section=section,
                metric=metric,
                protocol=proto,
                scenario=scenario,
                ber=ber,
                threshold=threshold,
                value=val,
                value_raw=val_raw,
                sd=sd,
                sd_raw=sd_raw,
                source=source,
                quality=quality,
                aggregation=aggregation,
            )
        )
    if skipped_values:
        warnings.append(
            f"reference/paper.csv: {skipped_values} row(s) had no numeric value and were treated as unknown"
        )
    return records, {"reference/paper.csv": len(rows)}, ok and path.exists()


# --------------------------------------------------------------------------- #
# Aggregation
# --------------------------------------------------------------------------- #


def aggregate_observed(records: list[ObsRecord]) -> dict[str, dict[tuple[Any, ...], ObsGroup]]:
    grouped: dict[str, dict[tuple[Any, ...], ObsGroup]] = {
        s: {} for s in SECTION_ORDER
    }
    buckets: dict[tuple[Any, ...], list[ObsRecord]] = defaultdict(list)
    for rec in records:
        key = (rec.section, rec.protocol, rec.scenario, rec.ber, rec.threshold)
        buckets[key].append(rec)

    for (section, proto, scenario, ber, threshold), recs in buckets.items():
        completed_known = any(r.completed is not None for r in recs)
        n_completed = sum(1 for r in recs if r.completed is True) if completed_known else 0
        group = ObsGroup(
            section=section,
            protocol=proto,
            scenario=scenario,
            ber=ber,
            threshold=threshold,
            records=recs,
            n_runs=len(recs),
            n_completed=n_completed,
            completed_known=completed_known,
        )
        # union of metric names present in any record
        metric_names: set[str] = set()
        for r in recs:
            metric_names.update(r.metrics.keys())
        for metric in metric_names:
            vals: list[float] = []
            for r in recs:
                if metric not in r.metrics:
                    continue
                vals.append(float(r.metrics[metric]))
            if not vals:
                continue
            mean = sum(vals) / len(vals)
            sd = statistics.stdev(vals) if len(vals) >= 2 else None
            group.metrics[metric] = MetricStat(
                mean=mean, sd=sd, n=len(vals), total=sum(vals)
            )
            for r in recs:
                if metric in r.notes:
                    group.metric_notes[metric] = r.notes[metric]
                    break
            if metric == "elapsed_s" and section == "6.4" and completed_known:
                note = (
                    "simulation end time includes the 60 s cutoff; "
                    f"{n_completed}/{len(recs)} completed (60 s = cap, not a completed download)"
                )
                completed_vals = [
                    float(r.metrics[metric])
                    for r in recs
                    if r.completed is True and metric in r.metrics
                ]
                if 0 < len(completed_vals) < len(recs):
                    comp_mean = sum(completed_vals) / len(completed_vals)
                    note += (
                        f"; completed-only mean {comp_mean:.3f} s "
                        f"(n={len(completed_vals)})"
                    )
                group.metric_notes[metric] = note
        groups = grouped[section]
        key = (proto, scenario, ber, threshold)
        groups[key] = group
    return grouped


def group_stat(group: ObsGroup, metric: str) -> Optional[MetricStat]:
    if metric == "completion_pct":
        if not group.completed_known or group.n_runs == 0:
            return None
        pct = 100.0 * group.n_completed / group.n_runs
        return MetricStat(mean=pct, sd=None, n=group.n_runs, total=None)  # type: ignore[arg-type]
    if metric == "completion_count":
        if not group.completed_known:
            return None
        return MetricStat(mean=float(group.n_completed), sd=None, n=group.n_runs, total=None)  # type: ignore[arg-type]
    return group.metrics.get(metric)


def select_reference(refs: list[RefRecord]) -> dict[tuple[Any, ...], RefRecord]:
    """Deduplicate reference rows per case/metric, preferring reported over digitized."""
    chosen: dict[tuple[Any, ...], RefRecord] = {}
    for ref in refs:
        key = (ref.section, ref.metric, ref.protocol, ref.scenario, ref.ber, ref.threshold)
        old = chosen.get(key)
        if old is None:
            chosen[key] = ref
            continue
        old_rank = quality_rank(old.quality)
        new_rank = quality_rank(ref.quality)
        if new_rank > old_rank:
            chosen[key] = ref
        elif new_rank == old_rank:
            # Prefer a mean reference over a summed one when both exist at equal quality.
            if old.aggregation == "sum" and ref.aggregation == "mean":
                chosen[key] = ref
            elif old.aggregation == ref.aggregation:
                # Keep first, but prefer one with an SD if the first has none.
                if old.sd is None and ref.sd is not None:
                    chosen[key] = ref
    return chosen


def ref_aggregation_display(
    refs_for_metric: dict[tuple[Any, ...], RefRecord], metric: str
) -> str:
    if not is_additive(metric):
        return "mean"
    sums = sum(1 for r in refs_for_metric.values() if r.aggregation == "sum")
    means = sum(1 for r in refs_for_metric.values() if r.aggregation != "sum")
    if sums > 0 and sums >= means:
        return "sum"
    return "mean"


# --------------------------------------------------------------------------- #
# Model for cards / comparison rows
# --------------------------------------------------------------------------- #


@dataclass
class TableRow:
    section: str
    metric: str
    protocol: str
    scenario: str
    ber: Optional[float]
    threshold: str
    condition_key: tuple[Any, ...]
    condition_label: str
    obs_stat: Optional[MetricStat]
    ref: Optional[RefRecord]
    basis: str
    difference: Optional[float]
    relative_error_pct: Optional[float]
    status: str
    notes: list[str]
    display_total: Optional[float]
    ref_is_sum: bool
    group: Optional[ObsGroup]
    obs_missing_reason: str
    is_completion: bool


@dataclass
class MetricCard:
    section: str
    metric: str
    rows: list[TableRow]
    chart_svg: str
    chart_filename: str
    card_meta: str
    legend_html: str
    chart_note: str
    ref_note: str
    has_obs: bool
    has_ref: bool
    digitized: bool
    display_agg: str
    show_total_col: bool
    has_data: bool


def build_cases(
    section: str,
    metric: str,
    groups: dict[tuple[Any, ...], ObsGroup],
    refs_by_key: dict[tuple[Any, ...], RefRecord],
    include_empty_file_groups: bool = True,
) -> list[tuple[str, str, Optional[float], str]]:
    """Return union of (protocol, scenario, ber, threshold) cases for table/chart."""
    cases: set[tuple[str, str, Optional[float], str]] = set()
    has_any_obs = any(group_stat(group, metric) is not None for group in groups.values())
    for key, group in groups.items():
        stat = group_stat(group, metric)
        if stat is not None:
            cases.add(key)
        elif (
            include_empty_file_groups
            and section == "6.4"
            and metric in {"elapsed_s", "completion_pct", "completion_count"}
        ):
            cases.add(key)
        elif has_any_obs:
            # Keep the full observed case grid for this metric so a missing cell is
            # visible as unknown rather than silently disappearing.
            cases.add(key)
    for ref in refs_by_key.values():
        cases.add((ref.protocol, ref.scenario, ref.ber, ref.threshold))
    return sorted(cases, key=lambda c: case_sort_key(section, metric, c))


def case_sort_key(section: str, metric: str, case: tuple[str, str, Optional[float], str]) -> tuple:
    proto, scenario, ber, threshold = case
    proto_i = PROTOCOL_ORDER.index(proto) if proto in PROTOCOL_ORDER else 99
    if section == "6.2":
        sc_order = ["no-loss", "data-loss", "retransmission-loss"]
        si = sc_order.index(scenario) if scenario in sc_order else 98
        return (si, proto_i, ber if ber is not None else 9e9, threshold)
    if section in {"6.3", "6.4"}:
        return (ber if ber is not None else 9e9, proto_i, scenario, threshold)
    if section == "6.5":
        sc_order = ["none", "mild", "severe"]
        th_order = ["1", "3", "4"]
        si = sc_order.index(scenario) if scenario in sc_order else 98
        ti = th_order.index(threshold) if threshold in th_order else 98
        return (si, ti, proto_i, scenario, ber if ber is not None else 9e9)
    return (scenario, proto_i, ber if ber is not None else 9e9, threshold)


def condition_for_case(
    section: str,
    metric: str,
    case: tuple[str, str, Optional[float], str],
) -> tuple[tuple[Any, ...], str, str]:
    proto, scenario, ber, threshold = case
    if section == "6.2":
        return (("scenario", scenario), scenario_display(scenario), scenario_display(scenario))
    if section in {"6.3", "6.4"}:
        label = format_ber(ber) if ber is not None else "BER unknown"
        return (("ber", ber), label, label)
    if section == "6.5":
        sc = scenario_display(scenario)
        th = threshold_display(threshold)
        combined = f"{sc} · {th}"
        return (("scenario_threshold", scenario, threshold), combined, combined)
    return (("other", scenario, ber, threshold), scenario_display(scenario), scenario_display(scenario))


def make_comparison_row(
    section: str,
    metric: str,
    case: tuple[str, str, Optional[float], str],
    group: Optional[ObsGroup],
    ref: Optional[RefRecord],
    display_agg: str,
) -> TableRow:
    proto, scenario, ber, threshold = case
    stat = group_stat(group, metric) if group is not None else None
    cond_key, cond_label, cond_plain = condition_for_case(section, metric, case)
    notes: list[str] = []
    if group is not None and metric in group.metric_notes:
        notes.append(group.metric_notes[metric])
    basis = "mean"
    if ref is not None and ref.aggregation == "sum" and is_additive(metric):
        basis = "sum"
    elif display_agg == "sum" and stat is not None and ref is None and is_additive(metric):
        # Only affects chart/table total presentation; no reference to compare against.
        basis = "mean"
    ref_is_sum = bool(ref is not None and basis == "sum")
    comp_obs: Optional[float] = None
    if stat is not None:
        if basis == "sum":
            comp_obs = stat.total
        else:
            comp_obs = stat.mean
    comp_ref: Optional[float] = ref.value if ref is not None else None
    difference: Optional[float] = None
    rel: Optional[float] = None
    if comp_obs is not None and comp_ref is not None:
        difference = comp_obs - comp_ref
        if abs(difference) < 1e-12:
            difference = 0.0
        rel = (difference / abs(comp_ref) * 100.0) if abs(comp_ref) >= 1e-15 else None
        status = "compared"
        if ref_is_sum:
            notes.append("reference is a sum across runs; observed total used for Δ")
    elif comp_obs is not None and comp_ref is None:
        status = "reference_unknown"
        if ref is None:
            notes.append("no reference row for this case/metric")
        else:
            notes.append("reference value missing")
    elif comp_obs is None and comp_ref is not None:
        status = "observed_unmatched"
        notes.append("reference row has no observed counterpart")
    else:
        status = "no_data"
        notes.append("neither observed nor reference value")
    if ref is not None and is_digitized_quality(ref.quality):
        notes.append("reference digitized from chart (approximate, not exact)")
    if ref is not None and ref.aggregation == "ambiguous":
        notes.append(
            "Fig. 8 caption says 'sum', but digitized decimal values imply per-run means: "
            "aggregation is ambiguous; Δ uses observed mean, observed Σ is shown separately"
        )
    if metric == "elapsed_s" and section == "6.4":
        if group is not None and group.completed_known:
            notes.append(
                f"completion: {group.n_completed}/{group.n_runs} runs; elapsed is simulation "
                "end time including 60 s cutoff (60 s = cap, never treated as a completed download)"
            )
        elif group is None:
            notes.append("elapsed reference only; no completed observed runs")
    if metric in {"completion_pct", "completion_count"} and group is not None:
        notes.append(f"file completion count: {group.n_completed}/{group.n_runs}")
    if (
        metric == "received_bytes_share_pct"
        and stat is None
        and group is not None
    ):
        total_del = sum(float(r.metrics.get("delivered_bytes", 0.0)) for r in group.records)
        if total_del <= 0:
            notes.append(
                "undefined: zero total delivered bytes across RDQ/SACK/TCP at this BER/seed "
                "(0/0 share; no 1e-3 stack in Fig. 9)"
            )
    obs_missing_reason = ""
    if stat is None:
        if (
            metric == "received_bytes_share_pct"
            and group is not None
            and sum(float(r.metrics.get("delivered_bytes", 0.0)) for r in group.records) <= 0
        ):
            obs_missing_reason = "undefined (0 total delivered bytes)"
        elif group is None:
            obs_missing_reason = "not measured"
        else:
            obs_missing_reason = "not measured"
    display_total: Optional[float] = None
    if (
        stat is not None
        and is_additive(metric)
        and basis != "sum"
        and (metric in SHOW_TOTAL_METRICS or display_agg == "sum")
    ):
        display_total = stat.total
    if ref is not None and ref_is_sum and stat is not None:
        display_total = stat.total
    return TableRow(
        section=section,
        metric=metric,
        protocol=proto,
        scenario=scenario,
        ber=ber,
        threshold=threshold,
        condition_key=cond_key,
        condition_label=cond_label,
        obs_stat=stat,
        ref=ref,
        basis=basis,
        difference=difference,
        relative_error_pct=rel,
        status=status,
        notes=notes,
        display_total=display_total,
        ref_is_sum=ref_is_sum,
        group=group,
        obs_missing_reason=obs_missing_reason,
        is_completion=metric in {"completion_pct", "completion_count"},
    )


# --------------------------------------------------------------------------- #
# SVG chart rendering
# --------------------------------------------------------------------------- #


def nice_scale(max_value: float) -> tuple[float, list[float]]:
    if max_value is None or max_value <= 0 or not math.isfinite(max_value):
        return 1.0, [0.0, 1.0]
    target_intervals = 5
    raw = max_value / target_intervals
    mag = 10.0 ** math.floor(math.log10(raw)) if raw > 0 else 1.0
    step = 10.0 * mag
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        if raw <= m * mag + 1e-15:
            step = m * mag
            break
    top = math.ceil(max_value / step - 1e-9) * step
    if top <= 0:
        top = step
    ticks: list[float] = []
    n = int(round(top / step))
    for i in range(n + 1):
        ticks.append(i * step)
    return top, ticks


def marker_shape(shape: str, cx: float, cy: float, r: float, fill: str, stroke: str, sw: float, title: str = "") -> str:
    if shape == "circle":
        body = f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" fill="{fill}" stroke="{stroke}" stroke-width="{sw:.2f}"/>'
    elif shape == "square":
        body = (
            f'<rect x="{cx - r:.2f}" y="{cy - r:.2f}" width="{2 * r:.2f}" height="{2 * r:.2f}" '
            f'rx="1.2" fill="{fill}" stroke="{stroke}" stroke-width="{sw:.2f}"/>'
        )
    elif shape == "triangle":
        h = r * 1.15
        body = (
            f'<path d="M {cx:.2f} {cy - h:.2f} L {cx + r * 1.05:.2f} {cy + r * 0.85:.2f} '
            f'L {cx - r * 1.05:.2f} {cy + r * 0.85:.2f} Z" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{sw:.2f}" stroke-linejoin="round"/>'
        )
    elif shape == "diamond":
        body = (
            f'<path d="M {cx:.2f} {cy - r * 1.15:.2f} L {cx + r * 1.15:.2f} {cy:.2f} '
            f'L {cx:.2f} {cy + r * 1.15:.2f} L {cx - r * 1.15:.2f} {cy:.2f} Z" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw:.2f}" stroke-linejoin="round"/>'
        )
    elif shape == "hexagon":
        pts = []
        for k in range(6):
            ang = math.pi / 3 * k + math.pi / 6
            pts.append(f"{cx + r * math.cos(ang):.2f},{cy + r * math.sin(ang):.2f}")
        body = (
            f'<polygon points="{" ".join(pts)}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{sw:.2f}" stroke-linejoin="round"/>'
        )
    else:
        body = f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" fill="{fill}" stroke="{stroke}" stroke-width="{sw:.2f}"/>'
    if title:
        return f"<g><title>{esc(title)}</title>{body}</g>"
    return body


def render_chart(
    section: str,
    metric: str,
    series_data: list[dict[str, Any]],
    x_labels: list[str],
    x_positions: list[float],
    use_log_x: bool,
    display_agg: str,
    reference_available: bool,
    observed_available: bool,
    connect_lines: bool,
) -> str:
    width, height = 760, 392
    left, right, top, bottom = 84, 18, 16, 64
    plot_w = width - left - right
    plot_h = height - top - bottom
    unit_txt = metric_unit(metric, section)
    y_label = metric_label(metric, section) + (f" ({unit_txt})" if unit_txt else "")
    if display_agg == "sum" and is_additive(metric):
        y_label += " — total"
    x_label = {
        "6.2": "Scenario",
        "6.3": "Bit error rate (BER)",
        "6.4": "Bit error rate (BER)",
        "6.5": "Fast Retransmit threshold",
    }.get(section, "Case")

    y_values: list[float] = []
    for s in series_data:
        for p in s["points"]:
            if p.get("obs") is not None:
                v = p["obs"]
                y_values.append(max(0.0, v))
                if p.get("obs_sd") is not None and display_agg != "sum":
                    y_values.append(max(0.0, v + p["obs_sd"]))
            if p.get("ref") is not None:
                v = p["ref"]
                y_values.append(max(0.0, v))
                if p.get("ref_sd") is not None:
                    y_values.append(max(0.0, v + p["ref_sd"]))
    max_y = max(y_values) if y_values else 1.0
    if max_y <= 0:
        top_y, ticks = 1.0, [0.0, 1.0]
    else:
        top_y, ticks = nice_scale(max_y * 1.04)

    def yy(v: float) -> float:
        return top + plot_h - (v / top_y) * plot_h

    def xx(pos: float) -> float:
        return left + pos

    # positions: pos in [0,1] relative to plot width
    n_x = len(x_positions)
    # category center spacing in pixels (useful for dodging markers)
    if n_x >= 2:
        xs_px = [xx(p * plot_w) for p in x_positions]
        spacing = min(abs(xs_px[i + 1] - xs_px[i]) for i in range(len(xs_px) - 1))
    else:
        spacing = plot_w
    m_series = max(1, len(series_data))
    if m_series > 1:
        dodge_step = min(20.0, max(8.0, spacing * 0.48 / (m_series - 1)))
    else:
        dodge_step = 0.0

    parts: list[str] = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-label="{esc(y_label + " by " + x_label)}" '
        f'font-family="Arial, Helvetica, \'DejaVu Sans\', sans-serif">'
    )
    parts.append(f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>')
    # horizontal grid + y ticks
    for t in ticks:
        yp = yy(t)
        parts.append(
            f'<line x1="{left:.2f}" y1="{yp:.2f}" x2="{left + plot_w:.2f}" y2="{yp:.2f}" '
            f'stroke="#e5e7eb" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{left - 12:.2f}" y="{yp + 4.5:.2f}" text-anchor="end" font-size="13" '
            f'fill="#475569">{esc(fmt_axis(t))}</text>'
        )
    # axes
    parts.append(
        f'<line x1="{left:.2f}" y1="{top:.2f}" x2="{left:.2f}" y2="{top + plot_h:.2f}" '
        f'stroke="#94a3b8" stroke-width="1.2"/>'
    )
    parts.append(
        f'<line x1="{left:.2f}" y1="{top + plot_h:.2f}" x2="{left + plot_w:.2f}" '
        f'y2="{top + plot_h:.2f}" stroke="#94a3b8" stroke-width="1.2"/>'
    )
    # y axis label
    yc = top + plot_h / 2
    parts.append(
        f'<text x="18" y="{yc:.2f}" text-anchor="middle" font-size="13.5" fill="#334155" '
        f'transform="rotate(-90 18 {yc:.2f})">{esc(y_label)}</text>'
    )
    # x ticks and labels
    xs_px = [xx(p * plot_w) for p in x_positions]
    for i, (label, xpx) in enumerate(zip(x_labels, xs_px)):
        parts.append(
            f'<line x1="{xpx:.2f}" y1="{top + plot_h:.2f}" x2="{xpx:.2f}" '
            f'y2="{top + plot_h + 5:.2f}" stroke="#94a3b8" stroke-width="1"/>'
        )
        lines = label.split("\n")
        for li, line in enumerate(lines[:2]):
            ly = top + plot_h + 20 + li * 15
            parts.append(
                f'<text x="{xpx:.2f}" y="{ly:.2f}" text-anchor="middle" font-size="13" '
                f'fill="#334155">{esc(line)}</text>'
            )
    parts.append(
        f'<text x="{left + plot_w / 2:.2f}" y="{height - 8:.2f}" text-anchor="middle" '
        f'font-size="13.5" fill="#334155">{esc(x_label)}</text>'
    )

    # Draw observed connecting lines first (behind markers).
    if connect_lines:
        for si, s in enumerate(series_data):
            offset = (si - (m_series - 1) / 2.0) * dodge_step
            pts: list[tuple[float, float]] = []
            segments: list[list[tuple[float, float]]] = []
            for p in s["points"]:
                if p.get("obs") is None:
                    if len(pts) >= 2:
                        segments.append(pts)
                    pts = []
                    continue
                xp = p["x_px"] + offset
                yp = yy(p["obs"])
                pts.append((xp, yp))
            if len(pts) >= 2:
                segments.append(pts)
            for seg in segments:
                d = " ".join(
                    ("M" if k == 0 else "L") + f" {x:.2f} {y:.2f}"
                    for k, (x, y) in enumerate(seg)
                )
                dash = s.get("dash")
                dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
                parts.append(
                    f'<path d="{d}" fill="none" stroke="{s["color"]}" stroke-width="1.7" '
                    f'stroke-opacity="0.62" stroke-linejoin="round" stroke-linecap="round"{dash_attr}/>'
                )

    # Error bars for observed mean (not for sum display)
    for si, s in enumerate(series_data):
        offset = (si - (m_series - 1) / 2.0) * dodge_step
        for p in s["points"]:
            if p.get("obs") is None or display_agg == "sum":
                continue
            sd = p.get("obs_sd")
            if sd is None:
                continue
            xp = p["x_px"] + offset
            lo = max(0.0, p["obs"] - sd)
            hi = p["obs"] + sd
            ylo, yhi = yy(lo), yy(hi)
            parts.append(
                f'<line x1="{xp:.2f}" y1="{ylo:.2f}" x2="{xp:.2f}" y2="{yhi:.2f}" '
                f'stroke="{s["color"]}" stroke-width="1.55" stroke-opacity="0.8"/>'
            )
            parts.append(
                f'<line x1="{xp - 4:.2f}" y1="{yhi:.2f}" x2="{xp + 4:.2f}" y2="{yhi:.2f}" '
                f'stroke="{s["color"]}" stroke-width="1.55" stroke-opacity="0.8"/>'
            )
            parts.append(
                f'<line x1="{xp - 4:.2f}" y1="{ylo:.2f}" x2="{xp + 4:.2f}" y2="{ylo:.2f}" '
                f'stroke="{s["color"]}" stroke-width="1.55" stroke-opacity="0.8"/>'
            )

    # Reference (open) markers then observed (filled) markers.
    for si, s in enumerate(series_data):
        offset = (si - (m_series - 1) / 2.0) * dodge_step
        shape = s.get("shape", "circle")
        color = s["color"]
        for p in s["points"]:
            xp = p["x_px"] + offset
            ref_val = p.get("ref")
            if ref_val is not None:
                yp = yy(ref_val)
                title = (
                    f'{s["name"]} · {p["x_label"]} · paper reference: '
                    f'{fmt_obs(ref_val, metric)} {metric_unit(metric, section)}'
                )
                if p.get("ref_sd") is not None:
                    title += f' ± {fmt_obs(p["ref_sd"], metric)}'
                title += f' [{p.get("ref_quality") or "quality unspecified"}]'
                parts.append(marker_shape(shape, xp, yp, 5.7, "#ffffff", color, 1.9, title))
        for p in s["points"]:
            xp = p["x_px"] + offset
            obs_val = p.get("obs")
            if obs_val is not None:
                yp = yy(obs_val)
                title = (
                    f'{s["name"]} · {p["x_label"]} · observed: '
                    f'{fmt_obs(obs_val, metric)} {metric_unit(metric, section)}'
                )
                if p.get("obs_sd") is not None and display_agg != "sum":
                    title += f' ± {fmt_obs(p["obs_sd"], metric)}'
                if p.get("obs_n") is not None:
                    title += f' (n={p["obs_n"]})'
                if display_agg == "sum":
                    title += " [total across runs]"
                parts.append(marker_shape(shape, xp, yp, 3.3, color, "#ffffff", 0.9, title))
    parts.append("</svg>")
    return "".join(parts)


def build_chart_data(
    section: str,
    metric: str,
    groups: dict[tuple[Any, ...], ObsGroup],
    refs_by_key: dict[tuple[Any, ...], RefRecord],
    display_agg: str,
    cases: list[tuple[str, str, Optional[float], str]],
) -> tuple[list[dict[str, Any]], list[str], list[float], bool, bool, bool, bool]:
    """Returns series_data, x_labels, x_positions, use_log_x, ref_available, obs_available, connect."""
    # x category key extraction
    def x_key(case: tuple[str, str, Optional[float], str]) -> Any:
        proto, scenario, ber, threshold = case
        if section == "6.2":
            return scenario
        if section in {"6.3", "6.4"}:
            return ber
        if section == "6.5":
            return threshold
        return scenario

    def series_key(case: tuple[str, str, Optional[float], str]) -> tuple[str, str]:
        proto, scenario, ber, threshold = case
        if section == "6.5":
            return (proto, scenario)
        return (proto, scenario if section in {"6.3", "6.4"} else "")

    # Determine distinct scenarios in 6.3/6.4 to decide whether series must include scenario.
    distinct_scenarios = {
        c[1] for c in cases if c[1]
    }
    include_scenario_in_protocol_series = (
        section in {"6.3", "6.4"} and len(distinct_scenarios) > 1
    )

    def series_label(skey: tuple[str, str]) -> str:
        proto, scenario = skey
        if section == "6.5":
            base = scenario_display(scenario) if scenario else "Unknown scenario"
            return f"{proto} · {base}" if proto and proto not in {"RDQ", ""} else base
        if include_scenario_in_protocol_series and scenario:
            return f"{proto} · {scenario_display(scenario)}"
        return proto or "Unknown"

    x_values: list[Any] = []
    for c in cases:
        xv = x_key(c)
        if xv not in x_values:
            x_values.append(xv)
    if section in {"6.3", "6.4"}:
        def xsort(v: Any) -> tuple:
            if v is None:
                return (1, 0.0)
            return (0, float(v))
        x_values.sort(key=xsort)
    elif section == "6.2":
        order = ["no-loss", "data-loss", "retransmission-loss"]
        x_values.sort(key=lambda v: order.index(v) if v in order else 99)
    elif section == "6.5":
        order = ["1", "3", "4"]
        x_values.sort(key=lambda v: order.index(v) if v in order else 99)
    else:
        x_values.sort(key=lambda v: str(v))

    if section in {"6.3", "6.4"}:
        x_labels = [format_ber(v) for v in x_values]
    elif section == "6.2":
        x_labels = []
        for v in x_values:
            if v == "no-loss":
                x_labels.append("No loss")
            elif v == "data-loss":
                x_labels.append("Fast retransmit\n(first-segment loss)")
            elif v == "retransmission-loss":
                x_labels.append("RTO after lost\nretransmission")
            else:
                x_labels.append(scenario_display(str(v)))
    elif section == "6.5":
        x_labels = [threshold_display(str(v)) for v in x_values]
    else:
        x_labels = [scenario_display(str(v)) for v in x_values]

    # x positions normalized 0..1. Log spacing for positive BER values.
    use_log_x = False
    x_positions: list[float] = []
    if section in {"6.3", "6.4"} and x_values and all(
        v is not None and float(v) > 0 for v in x_values
    ):
        logs = [math.log10(float(v)) for v in x_values]
        if len(set(round(l, 12) for l in logs)) > 1:
            use_log_x = True
            lo, hi = min(logs), max(logs)
            pad = 0.07
            for l in logs:
                pos = (l - lo) / (hi - lo)
                pos = pad + pos * (1 - 2 * pad)
                x_positions.append(pos)
        else:
            x_positions = [0.5 for _ in x_values]
    if not x_positions:
        n = max(1, len(x_values))
        if n == 1:
            x_positions = [0.5]
        else:
            for i in range(n):
                x_positions.append((i + 0.5) / n)

    # series ordering
    series_keys: list[tuple[str, str]] = []
    for c in cases:
        sk = series_key(c)
        if sk not in series_keys:
            series_keys.append(sk)
    if section == "6.5":
        sc_order = ["none", "mild", "severe"]
        series_keys.sort(
            key=lambda sk: (
                sc_order.index(sk[1]) if sk[1] in sc_order else 99,
                PROTOCOL_ORDER.index(sk[0]) if sk[0] in PROTOCOL_ORDER else 99,
                sk[0],
            )
        )
    else:
        series_keys.sort(
            key=lambda sk: (
                PROTOCOL_ORDER.index(sk[0]) if sk[0] in PROTOCOL_ORDER else 99,
                sk[0],
                sk[1],
            )
        )

    # Precompute pixel x for each x value
    left, right = 84, 18
    plot_w = 760 - left - right
    x_px_map = {v: left + p * plot_w for v, p in zip(x_values, x_positions)}

    series_data: list[dict[str, Any]] = []
    for si, sk in enumerate(series_keys):
        if section == "6.5":
            color = SCENARIO_COLORS.get(sk[1], FALLBACK_COLORS[si % len(FALLBACK_COLORS)])
            shape = SHAPES[si % 3]
            dash = [None, "5 3", "2 3"][si % 3]
        else:
            color = PROTOCOL_COLORS.get(sk[0], FALLBACK_COLORS[si % len(FALLBACK_COLORS)])
            shape = SHAPES[si % len(SHAPES)]
            dash = [None, "5 3", "2 3"][PROTOCOL_ORDER.index(sk[0]) % 3] if sk[0] in PROTOCOL_ORDER else None
        points: list[dict[str, Any]] = []
        for xi, xv in enumerate(x_values):
            # find a case matching this series and x
            match_case = None
            for c in cases:
                if x_key(c) != xv:
                    continue
                if series_key(c) != sk:
                    continue
                # prefer one with an observed stat or reference
                if match_case is None:
                    match_case = c
                if section in {"6.3", "6.4"} and include_scenario_in_protocol_series:
                    match_case = c
                    break
                if section not in {"6.3", "6.4"}:
                    match_case = c
                    break
            obs_val = obs_sd = obs_n = None
            ref_val = ref_sd = None
            ref_quality = ""
            ref_present = False
            obs_reason = ""
            if match_case is not None:
                proto, scenario, ber, threshold = match_case
                grp = groups.get(match_case)
                stat = group_stat(grp, metric) if grp is not None else None
                if stat is not None:
                    if display_agg == "sum" and is_additive(metric):
                        obs_val = stat.total
                        obs_sd = None
                    else:
                        obs_val = stat.mean
                        obs_sd = stat.sd
                    obs_n = stat.n
                elif grp is not None and metric == "received_bytes_share_pct":
                    obs_reason = "undefined (0 total delivered bytes)"
                ref = refs_by_key.get((proto, scenario, ber, threshold))
                if ref is not None and ref.value is not None:
                    if display_agg == "sum" and is_additive(metric):
                        if ref.aggregation == "sum":
                            ref_val = ref.value
                            ref_sd = ref.sd
                            ref_quality = ref.quality
                            ref_present = True
                    else:
                        if ref.aggregation != "sum":
                            ref_val = ref.value
                            ref_sd = ref.sd
                            ref_quality = ref.quality
                            ref_present = True
                        elif not is_additive(metric):
                            ref_val = ref.value
                            ref_sd = ref.sd
                            ref_quality = ref.quality
                            ref_present = True
            points.append(
                {
                    "x_value": xv,
                    "x_label": x_labels[xi] if xi < len(x_labels) else str(xv),
                    "x_px": x_px_map.get(xv, left),
                    "obs": obs_val,
                    "obs_sd": obs_sd,
                    "obs_n": obs_n,
                    "ref": ref_val,
                    "ref_sd": ref_sd,
                    "ref_quality": ref_quality,
                    "ref_present": ref_present,
                    "obs_reason": obs_reason,
                }
            )
        if any((p["obs"] is not None or p["ref"] is not None) for p in points):
            series_data.append(
                {
                    "name": series_label(sk),
                    "color": color,
                    "shape": shape,
                    "dash": dash,
                    "points": points,
                    "sk": sk,
                }
            )
    ref_available = any(p["ref"] is not None for s in series_data for p in s["points"])
    obs_available = any(p["obs"] is not None for s in series_data for p in s["points"])
    connect = section in {"6.3", "6.4", "6.5"}
    return series_data, x_labels, x_positions, use_log_x, ref_available, obs_available, connect


# --------------------------------------------------------------------------- #
# HTML pieces
# --------------------------------------------------------------------------- #


def legend_swatch(color: str, shape: str, dash: Optional[str]) -> str:
    if shape == "circle":
        inner = f'<circle cx="8" cy="8" r="4.2" fill="{color}"/>'
    elif shape == "square":
        inner = f'<rect x="3.8" y="3.8" width="8.4" height="8.4" rx="1" fill="{color}"/>'
    elif shape == "triangle":
        inner = f'<path d="M8 3.2 L12.2 12.2 L3.8 12.2 Z" fill="{color}"/>'
    elif shape == "diamond":
        inner = f'<path d="M8 2.8 L13.2 8 L8 13.2 L2.8 8 Z" fill="{color}"/>'
    else:
        inner = f'<circle cx="8" cy="8" r="4.2" fill="{color}"/>'
    return (
        f'<svg class="legend-swatch" width="16" height="16" viewBox="0 0 16 16" '
        f'aria-hidden="true">{inner}</svg>'
    )


def render_legend(series_data: list[dict[str, Any]]) -> str:
    items = []
    for s in series_data:
        items.append(
            f'<span class="legend-item">{legend_swatch(s["color"], s["shape"], s["dash"])}'
            f'<span>{esc(s["name"])}</span></span>'
        )
    items.append(
        '<span class="legend-item legend-key">'
        '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">'
        '<circle cx="8" cy="8" r="4.2" fill="#334155"/></svg><span>measured</span></span>'
    )
    items.append(
        '<span class="legend-item legend-key">'
        '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">'
        '<circle cx="8" cy="8" r="5.2" fill="#ffffff" stroke="#334155" stroke-width="1.8"/></svg>'
        '<span>paper ref.</span></span>'
    )
    return '<div class="legend">' + "".join(items) + "</div>"


def quality_badge(q: str) -> str:
    short = quality_short(q)
    digitized = is_digitized_quality(q)
    cls = "q-digitized" if digitized else ("q-reported" if short == "reported" else "q-other")
    prefix = "≈ " if digitized else ""
    title = f"quality: {q or 'unspecified'}"
    return (
        f'<span class="qbadge {cls}" title="{esc(title)}">{esc(prefix + short)}</span>'
    )


def ref_sources_note(refs: list[RefRecord]) -> str:
    if not refs:
        return "No reference rows in reference/paper.csv for this metric."
    seen: dict[tuple[str, str], int] = {}
    for r in refs:
        keysrc = (r.source or "source unspecified", r.quality or "quality unspecified")
        seen[keysrc] = seen.get(keysrc, 0) + 1
    chunks = []
    for (src, qual), count in sorted(seen.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        digit = is_digitized_quality(qual)
        qtxt = qual + (" — approximate, not exact" if digit else "")
        chunks.append(f"<span><strong>{esc(src)}</strong>: {esc(qtxt)}</span>")
    return "Reference sources: " + " · ".join(chunks)


def format_ref_cell(row: TableRow) -> str:
    ref = row.ref
    if ref is None:
        sub = "no reference row" if row.obs_stat is not None else "reference unknown"
        return f'<span class="unknown">unknown</span><span class="cell-sub">{esc(sub)}</span>'
    val_display = ref.value_raw if ref.value_raw and len(ref.value_raw) <= 16 else fmt_obs(ref.value, row.metric)
    if re.fullmatch(r"\d{4,}", val_display):
        val_display = f"{int(val_display):,}"
    sd_display = ""
    if ref.sd is not None:
        sd_display = ref.sd_raw if ref.sd_raw and len(ref.sd_raw) <= 12 else fmt_obs(ref.sd, row.metric)
        if re.fullmatch(r"\d{4,}", sd_display):
            sd_display = f"{int(sd_display):,}"
    prefix = "Σ " if row.ref_is_sum else ""
    main = f"{prefix}{esc(val_display)}"
    if sd_display:
        main += f" ± {esc(sd_display)}"
    badge = quality_badge(ref.quality)
    tooltip = (
        f"reference {val_display}"
        + (f" ± {sd_display}" if sd_display else "")
        + f"; quality: {ref.quality or 'unspecified'}; source: {ref.source or 'unspecified'}"
        + ("; total across runs" if row.ref_is_sum else "")
    )
    return (
        f'<span class="ref-main" title="{esc(tooltip)}">{main}</span> '
        f'<span class="ref-badge-line">{badge}</span>'
    )


def format_obs_cell(row: TableRow) -> str:
    stat = row.obs_stat
    if stat is None:
        return f'<span class="unknown">{esc(row.obs_missing_reason or "not measured")}</span>'
    if row.metric == "elapsed_s" and row.section == "6.4":
        group = row.group
        main = fmt_obs(stat.mean, row.metric)
        sd_txt = fmt_obs(stat.sd, row.metric) if stat.sd is not None else "n/a"
        sub = ""
        if group is not None and group.completed_known:
            sub = f"{group.n_completed}/{group.n_runs} completed"
            completed_vals = [
                float(r.metrics[row.metric])
                for r in group.records
                if r.completed is True and row.metric in r.metrics
            ]
            if 0 < len(completed_vals) < len(group.records):
                comp_mean = sum(completed_vals) / len(completed_vals)
                sub += (
                    f" · completed-only mean {fmt_obs(comp_mean, row.metric)} s "
                    f"(n={len(completed_vals)})"
                )
            elif len(completed_vals) == 0:
                sub += " · all at 60 s cap (not a completed download)"
        sub_html = (
            f'<span class="cell-sub">{esc(sub)}</span>' if sub else ""
        )
        return (
            f'<span class="num-main">{esc(main)}</span> '
            f'<span class="pm">±</span> <span class="sd">{esc(sd_txt)}</span> '
            f'<span class="n-inline">· n={stat.n}</span>{sub_html}'
        )
    if row.metric == "completion_pct":
        group = row.group
        if group is not None:
            return (
                f'<span class="num-main">{esc(fmt_obs(stat.mean, row.metric))}%</span> '
                f'<span class="n-inline">{group.n_completed}/{group.n_runs} completed</span>'
            )
    if row.metric == "completion_count":
        group = row.group
        if group is not None:
            return (
                f'<span class="num-main">{group.n_completed}</span> '
                f'<span class="n-inline">of {group.n_runs} runs</span>'
            )
    main = fmt_obs(stat.mean, row.metric)
    if stat.sd is not None:
        sd_txt = fmt_obs(stat.sd, row.metric)
    else:
        sd_txt = "n/a"
    n_txt = f"n={stat.n}"
    return (
        f'<span class="num-main">{esc(main)}</span> '
        f'<span class="pm">±</span> <span class="sd">{esc(sd_txt)}</span> '
        f'<span class="n-inline">· {esc(n_txt)}</span>'
    )


def format_delta_cell(row: TableRow) -> str:
    if row.difference is None:
        if row.obs_stat is None:
            return '<span class="unknown">—</span>'
        return '<span class="unknown">—</span>'
    diff_txt = fmt_signed(row.difference, row.metric)
    rel_txt = fmt_rel(row.difference, row.ref.value if row.ref else None)
    return (
        f'<span class="delta-main">{esc(diff_txt)}</span>'
        f'<span class="delta-rel">{esc(rel_txt)}</span>'
    )


def render_table(card: MetricCard) -> str:
    rows = card.rows
    if not rows:
        return (
            '<div class="empty-state">No observed or reference data are available for this metric '
            "in the supplied files.</div>"
        )
    show_total = card.show_total_col
    # Group rows by condition preserving sorted order
    condition_groups: list[tuple[tuple[Any, ...], str, list[TableRow]]] = []
    for row in rows:
        if not condition_groups or condition_groups[-1][0] != row.condition_key:
            condition_groups.append((row.condition_key, row.condition_label, [row]))
        else:
            condition_groups[-1][2].append(row)
    # sort rows inside condition by protocol order, then scenario/ref weirdness
    def row_sort(r: TableRow) -> tuple:
        pi = PROTOCOL_ORDER.index(r.protocol) if r.protocol in PROTOCOL_ORDER else 99
        return (pi, r.protocol, r.scenario, r.ber if r.ber is not None else 9e9, r.threshold, r.status)
    for i, (ck, cl, rlist) in enumerate(condition_groups):
        rlist.sort(key=row_sort)

    short_condition = card.section in {"6.3", "6.4"}
    if show_total:
        if short_condition:
            widths = ["13%", "9%", "24%", "12%", "24%", "18%"]
        else:
            widths = ["19%", "10%", "22%", "11%", "24%", "14%"]
        cols = [
            ("Condition", widths[0]),
            ("Protocol", widths[1]),
            ("Observed mean ± SD (n)", widths[2]),
            ("Σ total", widths[3]),
            ("Paper reference", widths[4]),
            ("Δ / rel. error", widths[5]),
        ]
        colgroup = "".join(f'<col style="width:{w}">' for _, w in cols)
    else:
        if short_condition:
            widths = ["14%", "10%", "27%", "24%", "25%"]
        else:
            widths = ["23%", "10%", "27%", "25%", "15%"]
        cols = [
            ("Condition", widths[0]),
            ("Protocol", widths[1]),
            ("Observed mean ± SD (n)", widths[2]),
            ("Paper reference", widths[3]),
            ("Δ / rel. error", widths[4]),
        ]
        colgroup = "".join(f'<col style="width:{w}">' for _, w in cols)
    out = [
        '<div class="table-wrap"><table class="metric-table">',
        f"<colgroup>{colgroup}</colgroup>",
        "<thead><tr>" + "".join(f"<th>{esc(c[0])}</th>" for c in cols) + "</tr></thead>",
        "<tbody>",
    ]
    for ck, cl, rlist in condition_groups:
        for ri, row in enumerate(rlist):
            classes = []
            if row.status == "reference_unknown":
                classes.append("row-ref-unknown")
            if row.status == "observed_unmatched":
                classes.append("row-obs-unmatched")
            if card.digitized:
                classes.append("row-digitized")
            cls_attr = f' class="{" ".join(classes)}"' if classes else ""
            out.append(f"<tr{cls_attr}>")
            if ri == 0:
                out.append(
                    f'<td class="cond" rowspan="{len(rlist)}">{esc(cl)}</td>'
                )
            proto_color = PROTOCOL_COLORS.get(row.protocol, "#64748b")
            out.append(
                f'<td class="proto"><span class="pdot" style="background:{proto_color}"></span>'
                f"{esc(row.protocol)}</td>"
            )
            out.append(f'<td class="obs">{format_obs_cell(row)}</td>')
            if show_total:
                if row.display_total is not None:
                    total_txt = fmt_obs(row.display_total, row.metric)
                elif row.obs_stat is not None and is_additive(row.metric):
                    total_txt = fmt_obs(row.obs_stat.total, row.metric)
                else:
                    total_txt = "—"
                out.append(f'<td class="tot">{esc(total_txt)}</td>')
            out.append(f'<td class="ref">{format_ref_cell(row)}</td>')
            out.append(f'<td class="delta">{format_delta_cell(row)}</td>')
            out.append("</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def table_mc_data(card: MetricCard) -> str:
    rows = card.rows
    n_cases = len({(r.protocol, r.scenario, r.ber, r.threshold) for r in rows})
    n_compared = sum(1 for r in rows if r.status == "compared")
    n_ref_unknown = sum(1 for r in rows if r.status in {"reference_unknown", "no_data"})
    n_unmatched = sum(1 for r in rows if r.status == "observed_unmatched")
    bits = [f"{n_cases} case{'s' if n_cases != 1 else ''}"]
    bits.append(f"{n_compared} compared")
    if n_ref_unknown:
        bits.append(f"{n_ref_unknown} ref. unknown")
    if n_unmatched:
        bits.append(f"{n_unmatched} ref. unmatched")
    return " · ".join(bits)


def render_card(card: MetricCard) -> str:
    label = metric_label(card.metric, card.section)
    unit = metric_unit(card.metric, card.section)
    meta_art = METRIC_ARTIFACTS.get((card.section, card.metric), "")
    title_bits = [esc(label)]
    if unit:
        title_bits.append(f'<span class="unit">({esc(unit)})</span>')
    if meta_art:
        title_bits.append(f'<span class="artifact-tag">{esc(meta_art)}</span>')
    header = (
        f'<div class="card-head">'
        f'<h3>{" ".join(title_bits)}</h3>'
        f'<div class="card-meta">{esc(table_mc_data(card))}</div>'
        f"</div>"
    )
    if not card.rows and not card.chart_svg:
        return (
            f'<article class="metric-card" id="{esc(card.section.replace(".", "") + "-" + card.metric)}">'
            f"{header}"
            '<div class="empty-state">No observed or reference data for this metric in the supplied files.</div>'
            f"</article>"
        )
    chart_block = ""
    if card.chart_svg:
        notes = []
        if card.display_agg == "sum" and is_additive(card.metric):
            notes.append("Plotted as totals across runs (Σ); error bars omitted for totals.")
        elif card.has_obs and any(
            r.obs_stat is not None and r.obs_stat.sd is not None for r in card.rows
        ):
            notes.append("Error bars = sample SD (n ≥ 2).")
        if not card.has_ref:
            notes.append("Reference unavailable for this metric — measured values shown only.")
        elif not card.has_obs:
            notes.append("Observed unavailable — reference values shown only.")
        if card.chart_note:
            notes.append(card.chart_note)
        note_html = '<div class="chart-note">' + " ".join(esc(n) for n in notes) + "</div>"
        chart_block = (
            '<div class="chart-block">'
            f"{card.legend_html}"
            f'<div class="chart-wrap">{card.chart_svg}</div>'
            f"{note_html}"
            f"</div>"
        )
    refnote = f'<div class="ref-note">{card.ref_note}</div>'
    return (
        f'<article class="metric-card" id="{esc(card.section.replace(".", "") + "-" + card.metric)}">'
        f"{header}"
        f'<div class="metric-body">{chart_block}{render_table(card)}</div>'
        f"{refnote}"
        f"</article>"
    )


def sanitize_notes_html(text: str) -> str:
    # Extract body if this is a complete HTML document.
    m = re.search(r"<body[^>]*>(.*?)</body>", text, re.I | re.S)
    if m:
        text = m.group(1)
    text = re.sub(r"<script\b[^>]*>.*?</script>", "", text, flags=re.I | re.S)
    text = re.sub(r"<style\b[^>]*>.*?</style>", "", text, flags=re.I | re.S)
    text = re.sub(r"\son[a-z]+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)", "", text, flags=re.I)
    text = re.sub(r"javascript\s*:", "", text, flags=re.I)
    if "<" not in text:
        paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        text = "".join("<p>" + esc(p).replace("\n", "<br>") + "</p>" for p in paras)
    return text.strip()


def load_notes_html(data_dir: Path, warnings: list[str]) -> tuple[str, bool]:
    path = data_dir / "notes.html"
    if not path.exists():
        return "", False
    try:
        text = path.read_text(encoding="utf-8-sig")
        return sanitize_notes_html(text), True
    except Exception as exc:
        warnings.append(f"Could not read {path}: {exc}")
        return "", False


def build_coverage_table(
    sections_present: dict[str, list[str]],
    observed_counts: dict[tuple[str, str], int],
    reference_counts: dict[tuple[str, str], int],
) -> str:
    out = [
        '<table class="coverage-table"><thead><tr>'
        "<th>Paper artifact</th><th>Section</th><th>Metrics covered</th>"
        "<th>Observed</th><th>Reference</th><th>Status</th>"
        "</tr></thead><tbody>"
    ]
    for name, section, metrics in ARTIFACTS:
        obs_total = sum(observed_counts.get((section, m), 0) for m in metrics)
        ref_total = sum(reference_counts.get((section, m), 0) for m in metrics)
        obs_metrics = sum(1 for m in metrics if observed_counts.get((section, m), 0) > 0)
        ref_metrics = sum(1 for m in metrics if reference_counts.get((section, m), 0) > 0)
        if obs_metrics == len(metrics) and ref_metrics == len(metrics):
            status = '<span class="cov cov-ok">covered</span>'
        elif obs_metrics > 0 and ref_metrics > 0:
            status = '<span class="cov cov-partial">partial</span>'
        elif obs_metrics > 0 and ref_metrics == 0:
            status = '<span class="cov cov-obs">observed only</span>'
        elif obs_metrics == 0 and ref_metrics > 0:
            status = '<span class="cov cov-ref">reference only</span>'
        else:
            status = '<span class="cov cov-none">no data</span>'
        metric_names = ", ".join(
            metric_label(m, section) + f" ({observed_counts.get((section, m), 0)} obs / {reference_counts.get((section, m), 0)} ref)"
            for m in metrics
        )
        out.append(
            f"<tr><td><strong>{esc(name)}</strong></td><td>{esc(section)}</td>"
            f"<td>{esc(metric_names)}</td>"
            f"<td class='cov-num'>{obs_total}</td><td class='cov-num'>{ref_total}</td>"
            f"<td>{status}</td></tr>"
        )
    out.append("</tbody></table>")
    return "".join(out)


def build_summary_kpis(
    n_input_runs: int,
    n_metrics: int,
    n_compared: int,
    n_ref_unknown: int,
    n_unmatched: int,
    n_digitized: int,
) -> str:
    items = [
        ("Input runs", n_input_runs, "valid raw rows"),
        ("Metric panels", n_metrics, "section × metric"),
        ("Compared rows", n_compared, "observed vs reference"),
        ("Ref. unknown", n_ref_unknown, "measured only"),
        ("Unmatched ref.", n_unmatched, "no observation"),
        ("Digitized refs", n_digitized, "approximate"),
    ]
    return (
        '<div class="kpis">'
        + "".join(
            f'<div class="kpi"><div class="kpi-num">{v}</div>'
            f'<div class="kpi-label">{esc(label)}</div>'
            f'<div class="kpi-sub">{esc(sub)}</div></div>'
            for label, v, sub in items
        )
        + "</div>"
    )


CSS = r"""
:root{
  --ink:#0f172a; --muted:#475569; --faint:#64748b; --line:#dbe3ec;
  --soft:#f5f8fb; --card:#ffffff; --accent:#0b6b5b;
  --warn:#9a3412; --warnbg:#fff7ed; --ok:#166534; --okbg:#f0fdf4;
  --blue:#1d4ed8;
}
*{box-sizing:border-box}
html{font-size:10px}
body{
  margin:0; background:#eef2f7; color:var(--ink);
  font-family:Arial, Helvetica, "DejaVu Sans", sans-serif;
  font-size:9.2pt; line-height:1.38;
  -webkit-print-color-adjust:exact; print-color-adjust:exact;
}
.page{max-width:1220px;margin:0 auto;padding:20px 22px 34px;background:#eef2f7}
.report{background:#fff;border:1px solid var(--line);border-radius:10px;overflow:hidden;box-shadow:0 6px 26px rgba(15,23,42,.07)}
.top{background:linear-gradient(120deg,#102a2c 0%,#134e4a 58%,#1e3a5f 100%);color:#f8fafc;padding:22px 26px 18px;position:relative;overflow:hidden}
.top:after{content:"";position:absolute;right:-40px;top:-70px;width:260px;height:260px;border:34px solid rgba(255,255,255,.05);border-radius:50%}
.top .eyebrow{font-size:7.2pt;letter-spacing:.15em;text-transform:uppercase;color:#99f6e4;font-weight:700}
.top h1{margin:5px 0 3px;font-size:22pt;line-height:1.08;letter-spacing:-.015em;font-weight:800;max-width:930px}
.top .sub{font-size:9.4pt;color:#dbeafe;max-width:860px}
.top .meta-row{display:flex;flex-wrap:wrap;gap:8px 16px;margin-top:11px;font-size:7.4pt;color:#cbd5e1}
.top a{color:#a7f3d0;text-decoration:underline;text-underline-offset:2px}
.print-hint{position:absolute;right:22px;bottom:12px;font-size:6.6pt;color:#94a3b8}
.caveat{margin:14px 18px 0;border:1px solid #fed7aa;background:var(--warnbg);border-left:4px solid #ea580c;border-radius:6px;padding:9px 12px;font-size:7.8pt;line-height:1.42;color:#431407}
.caveat strong{color:#7c2d12}
.callout{margin:10px 18px 0;border:1px solid #bae6fd;background:#f0f9ff;border-left:4px solid #0284c7;border-radius:6px;padding:8px 11px;font-size:7.8pt;color:#0c4a6e}
.callout.warn{border-color:#fecaca;background:#fef2f2;border-left-color:#dc2626;color:#7f1d1d}
.intro{margin:12px 18px 0;border:1px solid var(--line);border-radius:7px;background:#fbfdff;padding:11px 14px;font-size:8.5pt}
.intro h2{margin:0 0 5px;font-size:11.5pt;letter-spacing:-.01em}
.intro h3{margin:9px 0 3px;font-size:9.2pt}
.intro p{margin:5px 0;max-width:1020px}
.intro ul{margin:4px 0 4px 18px;padding:0}
.intro li{margin:2px 0}
.intro a{color:#0f5f9e}
.section-wrap{padding:0 18px 4px}
.summary-block{margin:12px 18px 2px}
.summary-block h2,.method h2{font-size:12pt;margin:0 0 6px;letter-spacing:-.01em}
.kpis{display:grid;grid-template-columns:repeat(6,1fr);gap:8px}
.kpi{border:1px solid var(--line);background:var(--soft);border-radius:6px;padding:7px 9px}
.kpi-num{font-size:15pt;font-weight:800;line-height:1;color:var(--accent)}
.kpi-label{font-size:7.4pt;font-weight:700;color:#1e293b;margin-top:3px}
.kpi-sub{font-size:6.4pt;color:var(--faint);margin-top:1px}
.coverage-table{width:100%;border-collapse:collapse;font-size:7.1pt;margin-top:2px}
.coverage-table th{background:#f1f5f9;text-align:left;padding:4px 6px;border-bottom:1px solid #cbd5e1;font-size:6.7pt;text-transform:uppercase;letter-spacing:.05em;color:#475569}
.coverage-table td{padding:3.5px 6px;border-bottom:1px solid #e8eef5;vertical-align:top}
.coverage-table tr:last-child td{border-bottom:none}
.cov-num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.cov{display:inline-block;font-size:6.2pt;font-weight:700;text-transform:uppercase;letter-spacing:.04em;border-radius:20px;padding:1px 6px;white-space:nowrap}
.cov-ok{background:#dcfce7;color:#14532d}
.cov-partial{background:#fef3c7;color:#78350f}
.cov-obs{background:#dbeafe;color:#1e3a8a}
.cov-ref{background:#ede9fe;color:#4c1d95}
.cov-none{background:#f1f5f9;color:#64748b}
.section{padding:0 18px 10px;margin-top:12px}
.section + .section{break-before:page;page-break-before:always}
.sec-head{display:flex;align-items:flex-end;justify-content:space-between;gap:12px;border-bottom:2px solid var(--ink);padding-bottom:5px;margin:0 0 5px}
.sec-head h2{margin:0;font-size:16pt;letter-spacing:-.015em;line-height:1.12}
.sec-head .sec-tag{font-size:7.2pt;color:var(--faint);text-align:right;line-height:1.35;white-space:nowrap}
.sec-scope{font-size:7.8pt;color:var(--muted);margin:0 0 9px;max-width:1120px}
.metric-card{border:1px solid var(--line);border-radius:8px;background:#fff;padding:9px 10px 8px;margin:0 0 9px;break-inside:avoid;page-break-inside:avoid}
.card-head{display:flex;justify-content:space-between;align-items:baseline;gap:10px;margin-bottom:5px}
.card-head h3{margin:0;font-size:10.6pt;letter-spacing:-.01em;line-height:1.2}
.card-head h3 .unit{font-weight:500;color:var(--muted);font-size:8.4pt}
.artifact-tag{display:inline-block;margin-left:5px;font-size:6.4pt;font-weight:700;color:#0f5132;background:#e7f6ee;border:1px solid #b9e4cf;border-radius:12px;padding:1px 6px;vertical-align:2px;letter-spacing:.01em}
.card-meta{font-size:6.9pt;color:var(--faint);white-space:nowrap;text-align:right}
.metric-body{display:grid;grid-template-columns:minmax(0,.88fr) minmax(0,1.12fr);gap:11px;align-items:start}
.chart-block{min-width:0}
.legend{display:flex;flex-wrap:wrap;gap:3px 11px;font-size:7.1pt;color:#334155;margin:0 0 2px 2px;line-height:1.3}
.legend-item{display:inline-flex;align-items:center;gap:4px;white-space:nowrap}
.legend-key{color:#64748b}
.legend-swatch{display:block;flex:none}
.chart-wrap{width:100%;line-height:0}
.chart-wrap svg{width:100%;height:auto;display:block}
.chart-note{font-size:6.7pt;color:var(--faint);margin-top:2px;line-height:1.3}
.table-wrap{min-width:0;overflow:hidden}
.metric-table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:6.6pt;line-height:1.18}
.metric-table th{background:#f1f5f9;color:#334155;text-align:left;padding:2.6px 3px;border-bottom:1px solid #cbd5e1;font-size:6.05pt;text-transform:uppercase;letter-spacing:.015em;font-weight:700;line-height:1.15}
.metric-table td{padding:2.3px 3px;border-bottom:1px solid #e8eef5;vertical-align:middle;overflow-wrap:anywhere}
.metric-table tbody tr:last-child td{border-bottom:none}
.metric-table td.cond{font-weight:700;color:#1e293b;border-right:1px solid #edf2f7;vertical-align:middle;background:#fbfdff}
.metric-table td.proto{white-space:nowrap;font-weight:700;color:#1e293b}
.metric-table td.obs,.metric-table td.delta,.metric-table td.tot{white-space:nowrap;font-variant-numeric:tabular-nums}
.metric-table td.ref{white-space:normal;font-variant-numeric:tabular-nums}
.ref-main{white-space:nowrap}
.metric-table td.obs .unknown,.metric-table td.obs .cell-sub{white-space:normal;display:block;line-height:1.15}
.metric-table td.tot{text-align:right;color:#334155}
.metric-table td.delta{color:#1e293b}
.pdot{display:inline-block;width:6px;height:6px;border-radius:50%;margin-right:4px;vertical-align:1px}
.num-main{font-weight:700}
.pm,.sd{color:#334155}
.n-inline{font-size:5.9pt;color:var(--faint);white-space:nowrap}
.ref-main{font-weight:600;color:#1e293b}
.ref-badge-line{display:inline}
.qbadge{display:inline-block;font-size:5.25pt;font-weight:700;text-transform:uppercase;letter-spacing:.02em;border-radius:8px;padding:0 4px;vertical-align:1px;white-space:nowrap}
.q-reported{background:#e7f6ee;color:#14532d;border:1px solid #b9e4cf}
.q-digitized{background:#fff4db;color:#78350f;border:1px solid #f3d38a}
.q-other{background:#f1f5f9;color:#475569;border:1px solid #dbe3ec}
.unknown{color:#64748b;font-style:italic;font-size:6.4pt}
.cell-sub{display:block;font-size:5.6pt;color:#94a3b8;font-style:normal;line-height:1.1}
.delta-main{font-weight:700;margin-right:3px}
.delta-rel{font-size:6pt;color:#475569;white-space:nowrap}
.ref-note{font-size:6.05pt;color:#64748b;margin-top:4px;line-height:1.28}
.ref-note span{white-space:normal}
.empty-state{border:1px dashed #cbd5e1;border-radius:6px;padding:10px;color:#64748b;font-size:7.6pt;background:#fbfdff}
.row-ref-unknown td.cond{box-shadow:inset 3px 0 0 #f59e0b}
.row-obs-unmatched td.cond{box-shadow:inset 3px 0 0 #8b5cf6}
.method{margin:14px 18px 20px;border-top:2px solid var(--ink);padding-top:9px;font-size:7.4pt;color:#334155;break-before:page;page-break-before:always}
.method h2{margin:0 0 6px;font-size:12pt}
.method p{margin:4px 0;max-width:1120px}
.method ul{margin:5px 0 8px 16px;padding:0}
.method li{margin:2px 0}
.method code{font-family:"DejaVu Sans Mono",Consolas,monospace;font-size:6.7pt;background:#f1f5f9;padding:0 3px;border-radius:2px;color:#0f172a}
.method .legend-defs{display:grid;grid-template-columns:repeat(3,1fr);gap:6px 14px;margin:7px 0}
.def{border:1px solid var(--line);border-radius:5px;padding:5px 7px;background:#fbfdff}
.def strong{color:#1e293b}
.footer{margin:0 18px 16px;padding-top:7px;border-top:1px solid var(--line);font-size:6.6pt;color:#94a3b8;display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap}
@page{size:A4 landscape;margin:9mm 10mm}
@media print{
  html{font-size:9.2px}
  body{background:#fff;font-size:8.4pt}
  .page{max-width:none;margin:0;padding:0;background:#fff}
  .report{border:none;border-radius:0;box-shadow:none}
  .top{padding:14px 18px 12px}
  .top h1{font-size:19pt}
  .top .sub{font-size:8.6pt}
  .print-hint{display:none}
  .caveat{margin:9px 12px 0;padding:6px 9px;font-size:7.1pt}
  .callout{margin:7px 12px 0;padding:6px 8px;font-size:7pt}
  .intro{margin:8px 12px 0;padding:8px 10px;font-size:7.5pt}
  .intro h2{font-size:10pt}
  .summary-block{margin:8px 12px 0}
  .summary-block h2,.method h2{font-size:10.5pt}
  .kpi{padding:4px 6px}
  .kpi-num{font-size:12pt}
  .coverage-table{font-size:6.4pt}
  .coverage-table td{padding:2px 4px}
  .coverage-table th{padding:2.5px 4px;font-size:6.1pt}
  .section-wrap{padding:0 12px 0}
  .section{padding:0 12px 4px;margin-top:6px}
  .sec-head h2{font-size:14pt;margin-bottom:2px}
  .sec-scope{font-size:7pt;margin-bottom:6px}
  .metric-card{padding:6px 7px 5px;margin:0 0 6px;border-radius:6px;break-inside:avoid}
  .card-head{margin-bottom:3px}
  .card-head h3{font-size:9.4pt}
  .artifact-tag{font-size:6pt;padding:0 4px}
  .card-meta{font-size:6.2pt}
  .metric-body{grid-template-columns:minmax(0,.88fr) minmax(0,1.12fr);gap:8px}
  .legend{font-size:6.4pt;gap:2px 8px;margin-bottom:1px}
  .chart-note{font-size:6pt}
  .metric-table{font-size:6.0pt;line-height:1.12}
  .metric-table th{font-size:5.55pt;padding:1.8px 2px}
  .metric-table td{padding:1.55px 2px}
  .n-inline{font-size:5.3pt}
  .qbadge{font-size:4.9pt;padding:0 3px}
  .ref-note{font-size:5.55pt;margin-top:2px}
  .empty-state{padding:7px;font-size:6.8pt}
  .method{margin:8px 12px 12px;font-size:6.8pt}
  .method ul{margin-left:14px}
  .footer{margin:0 12px 8px;font-size:6pt}
  .section{break-before:page;page-break-before:always}
  .method{break-before:page;page-break-before:always}
}
@media screen and (max-width:820px){
  .kpis{grid-template-columns:repeat(3,1fr)}
  .metric-body{grid-template-columns:1fr}
  .coverage-table{font-size:6.6pt}
}
"""


def build_html(
    out_dir: Path,
    cards_by_section: dict[str, list[MetricCard]],
    comparison_rows: list[TableRow],
    sections_present: dict[str, list[str]],
    obs_counts: dict[tuple[str, str], int],
    ref_counts: dict[tuple[str, str], int],
    files_info: list[tuple[str, bool]],
    input_counts: dict[str, int],
    reference_present: bool,
    notes_html: str,
    warnings: list[str],
    n_input_runs: int,
) -> str:
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    n_metrics = sum(len(v) for v in cards_by_section.values())
    n_compared = sum(1 for r in comparison_rows if r.status == "compared")
    n_ref_unknown = sum(1 for r in comparison_rows if r.status in {"reference_unknown", "no_data"})
    n_unmatched = sum(1 for r in comparison_rows if r.status == "observed_unmatched")
    n_digitized = 0
    seen_refs: set[tuple[Any, ...]] = set()
    for r in comparison_rows:
        if r.ref is not None and is_digitized_quality(r.ref.quality):
            key = (r.section, r.metric, r.ref.protocol, r.ref.scenario, r.ref.ber, r.ref.threshold, r.ref.source)
            if key not in seen_refs:
                seen_refs.add(key)
                n_digitized += 1

    parts: list[str] = []
    parts.append("<!doctype html>")
    parts.append('<html lang="en"><head><meta charset="utf-8">')
    parts.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    parts.append("<title>RDQ independent replication comparison</title>")
    parts.append(f"<style>{CSS}</style></head>")
    parts.append('<body><div class="page"><div class="report">')

    # Header / caveat
    parts.append('<header class="top">')
    parts.append('<div class="eyebrow">Independent replication comparison</div>')
    parts.append("<h1>RDQ vs TCP/SACK: measured results against a published reference</h1>")
    parts.append(
        '<div class="sub">Side-by-side comparison of this lab’s measurements with the '
        "reported values and figures in Albalawi (2026), <em>Electronics</em> 15(4), 802. "
        "Every reference value is shown with its source quality; unknown and unmatched "
        "cases are explicit.</div>"
    )
    parts.append(
        '<div class="meta-row">'
        f"<span>Generated: {esc(generated)}</span>"
        f'<span>Paper DOI: <a href="{PAPER_DOI}">{esc(PAPER_DOI)}</a></span>'
        f"<span>Outputs: report.html · comparison.csv · charts/*.svg</span>"
        "</div>"
    )
    parts.append('<div class="print-hint">A4 landscape · Chromium PDF (background graphics on)</div>')
    parts.append("</header>")

    parts.append(
        '<div class="caveat"><strong>Independent replication caveat.</strong> This report compares '
        "measurements from an independent lab implementation with values published in the paper "
        "below; it is not the original authors’ code, dataset, or result and is not endorsed by "
        "them. Implementation choices, simulator details, and environment can affect outcomes, so "
        "differences are descriptive rather than causal attributions. Reference values come only "
        "from <code>reference/paper.csv</code>; values marked “digitized” were read from figures "
        "and are approximate, not exact. Blank or “unknown” cells are not zero. "
        f'Paper: {esc(PAPER_CITE)} <a href="{PAPER_DOI}">{esc(PAPER_DOI)}</a>.</div>'
    )

    if warnings:
        warn_html = "".join(f"<div>{esc(w)}</div>" for w in warnings[:18])
        if len(warnings) > 18:
            warn_html += f"<div>… and {len(warnings) - 18} more warning(s) in the run log.</div>"
        parts.append(f'<div class="callout warn"><strong>Input notes.</strong>{warn_html}</div>')
    elif not reference_present:
        parts.append(
            '<div class="callout warn"><strong>Reference unavailable.</strong> '
            "reference/paper.csv was not found; reference columns read “unknown” and charts show "
            "measured values only.</div>"
        )

    if notes_html:
        parts.append(f'<section class="intro">{notes_html}</section>')
        intro_heading = ""
    else:
        parts.append(
            '<section class="intro">'
            "<h2>How to read this report</h2>"
            "<p>Each section mirrors a results section of the paper. Every metric panel combines "
            "an inline SVG graph with a case table: measured mean ± sample standard deviation and "
            "number of runs, paper reference (with source quality), signed difference "
            "(observed − reference), and relative error. Relative error is shown as n/a when the "
            "reference value is zero. A reference value is never inferred from an observation.</p>"
            "<ul>"
            "<li><strong>Measured</strong>: aggregation of raw rows from this lab’s inputs.</li>"
            "<li><strong>Paper reference</strong>: reported table values or digitized chart values, "
            "labelled by quality; digitized values are approximate.</li>"
            "<li><strong>Totals</strong>: when a paper figure sums RTOs, spurious retransmissions or "
            "duplicate bytes, the Σ column shows observed totals and the comparison uses the total.</li>"
            "<li><strong>Fixed-file runs</strong>: completion counts are reported explicitly; elapsed "
            "time is the simulation end time including the 60 s cutoff. A 60 s value means the run hit "
            "the cap, not that it completed the download; a completed-only mean is noted where relevant.</li>"
            "</ul></section>"
        )

    ref_file_status = "present" if reference_present else "missing"
    all_counts = " · ".join(
        f"{name}: {input_counts.get(name, 0)} rows{' (missing)' if not ok else ''}"
        for name, ok in files_info
    )
    parts.append(
        '<div class="callout"><strong>Inputs.</strong> '
        f"{esc(all_counts)} · reference/paper.csv: {ref_file_status}. "
        "No synthetic or imputed observations are added.</div>"
    )

    # Summary KPIs + coverage
    parts.append('<section class="summary-block"><h2>Coverage at a glance</h2>')
    parts.append(
        build_summary_kpis(
            n_input_runs, n_metrics, n_compared, n_ref_unknown, n_unmatched, n_digitized
        )
    )
    parts.append(
        build_coverage_table(sections_present, obs_counts, ref_counts)
    )
    parts.append("</section>")

    # Sections
    parts.append('<div class="section-wrap">')
    for section in SECTION_ORDER:
        meta = SECTION_META[section]
        cards = cards_by_section.get(section, [])
        if not cards and not any(ref_counts.get((section, m), 0) for m in SECTION_METRICS[section]):
            # Keep the section shell only if it has any cards/refs; otherwise a compact notice.
            pass
        parts.append(f'<section class="section" id="sec-{section.replace(".", "")}">')
        parts.append('<div class="sec-head">')
        parts.append(f"<h2>{esc(meta['title'])}</h2>")
        parts.append(
            f'<div class="sec-tag">Reference: {esc(meta["artifacts"])}<br>'
            f"Section {esc(section)}</div>"
        )
        parts.append("</div>")
        parts.append(f'<p class="sec-scope">{esc(meta["scope"])}</p>')
        if not cards:
            parts.append(
                '<div class="empty-state">No metric panels could be built for this section from the supplied files.</div>'
            )
        for card in cards:
            parts.append(render_card(card))
        parts.append("</section>")
    parts.append("</div>")

    # Method notes
    parts.append('<section class="method"><h2>Method, normalization and transparency notes</h2>')
    parts.append(
        "<ul>"
        "<li><strong>Observed values.</strong> Grouped by section, protocol, scenario, BER and "
        "threshold (reorder section). Mean = arithmetic mean of available runs; SD = sample standard "
        "deviation (n−1 denominator). When n=1, sample SD is shown as n/a. n counts non-missing "
        "values for that metric (all runs for fixed-file elapsed time, which includes the 60 s "
        "cutoff; a completed-only mean is noted separately where relevant).</li>"
        "<li><strong>Unknown / unmatched.</strong> A case with observations but no reference row is "
        "labelled <em>reference unknown</em> (ref. column “unknown”); a reference row with no "
        "observation is labelled <em>observed unmatched</em> (“not measured”). Such rows are kept "
        "visible rather than dropped.</li>"
        "<li><strong>Differences.</strong> Signed difference = observed mean (or observed total when "
        "the reference is a sum) − paper reference. Relative error = difference / |reference| × 100%; "
        "shown as <code>n/a (ref=0)</code> when the reference is zero. Positive means the lab value "
        "is higher.</li>"
        "<li><strong>Totals.</strong> For additive metrics (RTO count, spurious retransmissions / "
        "bytes, duplicate bytes), Σ is the sum across runs in a case. When a reference row is "
        "identified as a total (for example Fig. 8’s summed RTO/spurious counts, or an explicit "
        "aggregation field), the table and graph use observed totals for comparison; otherwise the "
        "mean is compared and the total is still shown for transparency.</li>"
        "<li><strong>Fixed-file completion.</strong> Section 6.4 shows completed / total runs and "
        "completion percentage separately. Elapsed time is the simulation end time with the 60 s cap "
        "(60 s indicates the cutoff, never a completed download); a completed-only mean is noted "
        "separately. Goodput, delivery, duplicate-byte, RTO and efficiency metrics use all observed "
        "runs and are labelled accordingly.</li>"
        "<li><strong>Derived observed metrics.</strong> §6.3 received-bytes share is derived per seed "
        "as 100 × delivered_bytes / Σ delivered_bytes across RDQ, SACK and TCP at the same BER and "
        "seed; a zero denominator (1e-3) is explicitly undefined and never plotted as 0%. Where §6.3 "
        "raw input lacks an explicit spurious-segment count, spurious_segments = duplicate_bytes / "
        "1500 B payload (full TCP/SACK/RDQ payload size from the simulators) and is labelled approximate; "
        "an explicit count is used when present. §6.3 efficiency at 1e-3 with no delivered bytes uses "
        "the paper’s 0% display convention but is explicitly labelled physically undefined (0/0).</li>"
        "<li><strong>Fig. 8 aggregation ambiguity.</strong> Figure 8’s caption says “sum” of RTOs and "
        "spurious retransmissions, but its digitized bar values include decimals (e.g. 10.4, 283.8, "
        "0.2) consistent with per-run means across five seeds. Both observed mean and Σ total are "
        "shown; Δ assumes the reference is a mean. The aggregation assumption is flagged on the panel.</li>"
        "<li><strong>Normalization.</strong> BER is compared as a float (e.g. <code>1e-8</code>, "
        "<code>1.00 × 10⁻⁸</code> and <code>10⁻⁸</code> are identical). Thresholds are canonicalized "
        "to 1 (aggressive), 3 (default), 4 (conservative). Scenario names are mapped to the "
        "paper’s no-loss / data-loss / retransmission-loss / stream / file / none / mild / severe "
        "cases. In section 6.2, duplicate-byte accounting is matched to “Spurious Retx (bytes)” "
        "when the input uses duplicate_bytes.</li>"
        "<li><strong>Reference resolution.</strong> If the same case appears more than once in "
        "paper.csv, a reported/table value is preferred over a digitized one; ties prefer a mean "
        "reference. Sources and qualities of retained rows are listed under each panel. Quality "
        "labels are copied from paper.csv; “digitized” means chart-derived and approximate, not "
        "an exact published number.</li>"
        "<li><strong>Charts.</strong> Inline SVG; protocol series use distinct colors, marker shapes "
        "and dash patterns (not color alone). BER axes are logarithmically spaced when all BER "
        "values are positive. Filled markers are observed; open markers are paper references. "
        "Error bars show sample SD where n≥2 and a mean is plotted; totals omit error bars. No "
        "point labels are drawn, to avoid overlap.</li>"
        "<li><strong>Outputs.</strong> <code>report.html</code> (self-contained), "
        "<code>comparison.csv</code> (long-form comparison rows), and <code>charts/*.svg</code> "
        "(standalone copies of each panel). Print with Chromium using A4 landscape and background "
        "graphics enabled.</li>"
        "</ul>"
    )
    parts.append('<div class="legend-defs">')
    parts.append(
        '<div class="def"><strong>Reported</strong><br>Value copied from a table or explicit text '
        "in the paper (reference quality field says table/reported/exact).</div>"
    )
    parts.append(
        '<div class="def"><strong>≈ Digitized</strong><br>Value read from a figure; approximate '
        "and not exact. Δ against such a reference includes digitization uncertainty.</div>"
    )
    parts.append(
        '<div class="def"><strong>Unknown</strong><br>No reference row (or no numeric value) was '
        "supplied; only measured data are shown. Not a zero.</div>"
    )
    parts.append("</div>")
    parts.append(
        "<p><strong>Independent replication scope.</strong> The lab measurements are produced by "
        "an independent implementation and are not the authors’ artifact. The paper itself notes "
        "that its evaluation uses primitive NewReno-style loss recovery without congestion-control "
        "confounding; transport stacks differ from real deployments. Treat comparisons as "
        "descriptive evidence under the supplied reference data, not as an official reproduction."
        "</p>"
    )
    parts.append("</section>")

    parts.append(
        '<div class="footer">'
        f"<span>RDQ replication comparison · generated {esc(generated)}</span>"
        f'<span>Reference: <a href="{PAPER_DOI}">{esc(PAPER_DOI)}</a> · all measured values from supplied CSVs</span>'
        "</div>"
    )
    parts.append("</div></div></body></html>")
    return "".join(parts)


# --------------------------------------------------------------------------- #
# CSV writer
# --------------------------------------------------------------------------- #


CSV_COLUMNS = [
    "section",
    "metric",
    "protocol",
    "scenario",
    "ber",
    "threshold",
    "observed_mean",
    "observed_sd",
    "observed_n",
    "observed_total",
    "n_runs",
    "n_completed",
    "reference_value",
    "reference_sd",
    "reference_aggregation",
    "difference",
    "relative_error_pct",
    "reference_quality",
    "reference_source",
    "status",
    "notes",
]


def fmt_csv_num(x: Optional[float]) -> str:
    if x is None:
        return ""
    return f"{x:.10g}"


def write_comparison_csv(out_dir: Path, rows: list[TableRow]) -> None:
    path = out_dir / "comparison.csv"
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for r in rows:
            ref = r.ref
            stat = r.obs_stat
            basis = r.basis
            if stat is not None:
                obs_mean = stat.mean
                obs_sd = stat.sd
                obs_n = stat.n
                obs_total = stat.total if is_additive(r.metric) else None
            else:
                obs_mean = obs_sd = None
                obs_n = 0
                obs_total = None
            diff = r.difference
            rel = r.relative_error_pct
            rel_csv = fmt_csv_num(rel)
            if diff is not None and ref is not None and abs(ref.value) < 1e-15:
                rel_csv = "n/a"
            notes = list(r.notes)
            if ref is not None:
                ref_val = ref.value
                ref_sd = ref.sd
                ref_agg = ref.aggregation
                ref_q = ref.quality
                ref_src = ref.source
            else:
                ref_val = ref_sd = None
                ref_agg = ""
                ref_q = ""
                ref_src = ""
            group = r.group
            n_runs = group.n_runs if group is not None else ""
            n_completed = group.n_completed if (group is not None and group.completed_known) else ""
            if r.metric in {"completion_pct", "completion_count"} and group is not None:
                note = f"file completion count: {group.n_completed}/{group.n_runs}"
                if note not in notes:
                    notes.append(note)
            if r.status == "reference_unknown" and not ref:
                notes.append("measured only; no reference row")
            if r.metric == "completion_pct" and stat is not None:
                # observed_mean is the completion percentage; observed_total is not meaningful
                pass
            writer.writerow(
                {
                    "section": r.section,
                    "metric": r.metric,
                    "protocol": r.protocol,
                    "scenario": r.scenario,
                    "ber": ber_plain(r.ber),
                    "threshold": r.threshold,
                    "observed_mean": fmt_csv_num(obs_mean),
                    "observed_sd": fmt_csv_num(obs_sd),
                    "observed_n": obs_n if obs_n else "",
                    "observed_total": fmt_csv_num(obs_total),
                    "n_runs": n_runs,
                    "n_completed": n_completed,
                    "reference_value": fmt_csv_num(ref_val),
                    "reference_sd": fmt_csv_num(ref_sd),
                    "reference_aggregation": ref_agg,
                    "difference": fmt_csv_num(diff),
                    "relative_error_pct": rel_csv,
                    "reference_quality": ref_q,
                    "reference_source": ref_src,
                    "status": r.status,
                    "notes": "; ".join(dict.fromkeys(n for n in notes if n)),
                }
            )


# --------------------------------------------------------------------------- #
# Main build
# --------------------------------------------------------------------------- #


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Build self-contained RDQ replication report (HTML, CSV, SVG charts)."
    )
    p.add_argument(
        "--data-dir",
        default=None,
        help="Directory containing tcp/, rdq/, reorder/, reference/ and optional notes.html "
        "(default: directory containing this script).",
    )
    p.add_argument(
        "--output-dir",
        default=None,
        help="Directory for report.html, comparison.csv and charts/ (default: script directory).",
    )
    p.add_argument(
        "--notes",
        default=None,
        help="Optional HTML intro file; defaults to <data-dir>/notes.html when present.",
    )
    return p.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    data_dir = Path(args.data_dir).resolve() if args.data_dir else SCRIPT_DIR
    out_dir = Path(args.output_dir).resolve() if args.output_dir else SCRIPT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    charts_dir = out_dir / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []

    records, input_counts, files_info = load_observed(data_dir, warnings)
    ref_records, ref_counts_map, reference_present = load_reference(data_dir, warnings)
    input_counts.update(ref_counts_map)

    # optional notes
    notes_html = ""
    if args.notes:
        npath = Path(args.notes).resolve()
        if npath.exists():
            try:
                notes_html = sanitize_notes_html(npath.read_text(encoding="utf-8-sig"))
            except Exception as exc:
                warnings.append(f"Could not read notes file {npath}: {exc}")
        else:
            warnings.append(f"Notes file not found: {npath}")
    else:
        notes_html, _ = load_notes_html(data_dir, warnings)

    grouped_obs = aggregate_observed(records)
    refs_selected = select_reference(ref_records)

    # Map reference rows by section+metric
    refs_by_section_metric: dict[tuple[str, str], dict[tuple[Any, ...], RefRecord]] = defaultdict(dict)
    for key, ref in refs_selected.items():
        section, metric, proto, scenario, ber, threshold = key
        case_key = (proto, scenario, ber, threshold)
        refs_by_section_metric[(section, metric)][case_key] = ref

    # Observed metric names present (only known/expected metrics + those referenced)
    observed_metric_names: dict[str, set[str]] = {s: set() for s in SECTION_ORDER}
    for section in SECTION_ORDER:
        for group in grouped_obs[section].values():
            for metric, stat in group.metrics.items():
                if stat is not None:
                    observed_metric_names[section].add(metric)
        # completion metrics are derived
        if any(g.completed_known for g in grouped_obs[section].values()):
            if section == "6.4":
                observed_metric_names[section].add("completion_pct")
            # completion_count only if referenced
            if ("6.4", "completion_count") in refs_by_section_metric or any(
                s == "6.4" and m == "completion_count" for (s, m) in refs_by_section_metric
            ):
                observed_metric_names[section].add("completion_count")
    # reference metrics present
    refs_by_sm_raw: dict[tuple[str, str], dict[tuple[Any, ...], RefRecord]] = refs_by_section_metric

    observed_counts: dict[tuple[str, str], int] = defaultdict(int)
    reference_counts: dict[tuple[str, str], int] = defaultdict(int)
    for section in SECTION_ORDER:
        for group in grouped_obs[section].values():
            for metric in group.metrics:
                observed_counts[(section, metric)] += 1
        if any(g.completed_known for g in grouped_obs[section].values()):
            observed_counts[(section, "completion_pct")] += sum(
                1 for g in grouped_obs[section].values() if g.completed_known
            )
            if any(m == "completion_count" for (s, m) in refs_by_sm_raw if s == section):
                observed_counts[(section, "completion_count")] += sum(
                    1 for g in grouped_obs[section].values() if g.completed_known
                )
        for (s, metric), rmap in refs_by_sm_raw.items():
            if s == section:
                reference_counts[(section, metric)] = len(rmap)
    # add reference-only metrics counts already covered; reference metrics may exist with no observed
    sections_present: dict[str, list[str]] = {
        s: sorted({m for (sec, m) in refs_by_sm_raw if sec == s} | observed_metric_names[s])
        for s in SECTION_ORDER
    }

    cards_by_section: dict[str, list[MetricCard]] = {s: [] for s in SECTION_ORDER}
    comparison_rows: list[TableRow] = []

    for section in SECTION_ORDER:
        expected = SECTION_METRICS[section]
        ref_metrics_here = sorted(
            {
                metric
                for (sec, metric) in refs_by_sm_raw
                if sec == section
            }
            - set(expected)
        )
        # Only include observed extras that are referenced, plus expected. Expected always included.
        metrics_for_section = list(expected)
        for m in ref_metrics_here:
            if m not in metrics_for_section:
                metrics_for_section.append(m)
        # Observed metric names that are referenced but not expected are in ref_metrics_here.
        # Also include completion_count when referenced even if not in expected (in ref_metrics_here).
        for metric in metrics_for_section:
            groups = grouped_obs[section]
            refs_map = refs_by_sm_raw.get((section, metric), {})
            display_agg = ref_aggregation_display(refs_map, metric)
            # Determine all observed groups (for empty file handling)
            cases = build_cases(section, metric, groups, refs_map)
            # If the metric is expected but has literally no data/ref, make an empty card.
            if not cases:
                cards_by_section[section].append(
                    MetricCard(
                        section=section,
                        metric=metric,
                        rows=[],
                        chart_svg="",
                        chart_filename="",
                        card_meta="",
                        legend_html="",
                        chart_note="",
                        ref_note=(
                            ref_sources_note([])
                            if not refs_map
                            else ""
                        ),
                        has_obs=False,
                        has_ref=False,
                        digitized=False,
                        display_agg=display_agg,
                        show_total_col=False,
                        has_data=False,
                    )
                )
                continue

            # Build table rows
            rows: list[TableRow] = []
            for case in cases:
                proto, scenario, ber, threshold = case
                group = groups.get(case)
                ref = refs_map.get(case)
                row = make_comparison_row(section, metric, case, group, ref, display_agg)
                rows.append(row)
                comparison_rows.append(row)

            # Sort rows for table/CSV
            rows.sort(key=lambda r: (condition_sort_key(r), protocol_sort_key(r.protocol), r.protocol, r.scenario, r.ber if r.ber is not None else 9e9, r.threshold))

            has_obs = any(r.obs_stat is not None for r in rows)
            has_ref = any(r.ref is not None for r in rows)
            digitized = any(r.ref is not None and is_digitized_quality(r.ref.quality) for r in rows)
            show_total_col = any(
                (r.display_total is not None and r.obs_stat is not None and is_additive(metric) and (r.obs_stat.n > 1 or r.ref_is_sum))
                for r in rows
            )
            # Build chart
            series_data, x_labels, x_positions, use_log_x, ref_available, obs_available, connect = build_chart_data(
                section, metric, groups, refs_map, display_agg, cases
            )
            chart_svg = ""
            chart_filename = ""
            legend_html = ""
            chart_note = ""
            if series_data:
                chart_svg = render_chart(
                    section,
                    metric,
                    series_data,
                    x_labels,
                    x_positions,
                    use_log_x,
                    display_agg,
                    ref_available,
                    obs_available,
                    connect,
                )
                legend_html = render_legend(series_data)
                chart_filename = f"{section.replace('.', '')}_{re.sub(r'[^a-z0-9_]+', '_', metric.lower())}.svg"
                # extra notes from series/cases
                extra_bits = []
                missing_ref_cases = 0
                unmatched_ref_cases = 0
                for r in rows:
                    if r.obs_stat is not None and r.ref is None:
                        missing_ref_cases += 1
                    elif r.ref is not None and r.obs_stat is None:
                        unmatched_ref_cases += 1
                no_data_cases = sum(1 for r in rows if r.obs_stat is None and r.ref is None)
                if missing_ref_cases:
                    extra_bits.append(f"Reference unknown for {missing_ref_cases} case row(s); measured values shown where available.")
                if unmatched_ref_cases:
                    extra_bits.append(f"{unmatched_ref_cases} reference row(s) have no observation.")
                if no_data_cases:
                    extra_bits.append(f"{no_data_cases} case row(s) have neither observation nor reference.")
                if any(
                    r.ref is not None
                    and r.ref.aggregation == "sum"
                    and not r.ref_is_sum
                    for r in rows
                ):
                    extra_bits.append("Some summed reference rows are not plotted on the mean graph; see table.")
                if any(
                    r.ref is not None and r.ref.aggregation == "ambiguous" for r in rows
                ):
                    extra_bits.append(
                        "Fig. 8 caption says 'sum' but the digitized values include decimals consistent "
                        "with per-run means: aggregation is ambiguous. Observed mean is plotted and "
                        "both mean and Σ total are shown in the table (Δ assumes mean)."
                    )
                if section == "6.3" and metric == "spurious_segments":
                    extra_bits.append(
                        "Observed spurious segments are approximate (duplicate_bytes / 1500 B payload) "
                        "where raw input has no explicit per-segment count."
                    )
                if section == "6.3" and metric == "received_bytes_share_pct":
                    extra_bits.append(
                        "Observed share is derived per seed from delivered_bytes across RDQ, SACK and "
                        "TCP at the same BER/seed (composition share, not per-protocol delivery); "
                        "1e-3 is undefined (zero total delivered bytes)."
                    )
                if section == "6.4" and metric == "elapsed_s":
                    extra_bits.append(
                        "Points are simulation end time including the 60 s cutoff; 60 s means the run "
                        "hit the cap, not that the download completed. Completion counts and completed-only "
                        "means are in the observed table cells."
                    )
                chart_note = " ".join(extra_bits)

            # ref note
            refs_in_rows = [r.ref for r in rows if r.ref is not None]
            ref_note_parts = [ref_sources_note(refs_in_rows)]
            if any(r.ref_is_sum for r in rows):
                ref_note_parts.append(
                    "Some reference rows are totals across runs (Σ); Δ compares observed totals and the graph uses totals."
                )
            if any(
                r.ref is not None and r.ref.aggregation == "ambiguous" for r in rows
            ):
                ref_note_parts.append(
                    "Figure 8 aggregation assumption: the caption says “sum”, but the digitized "
                    "bar values have decimals consistent with per-run means. Both observed mean "
                    "and Σ total are shown; Δ assumes the reference is a per-run mean. If the "
                    "source intended sums, the Σ column is the matching comparison."
                )
            if section == "6.4" and metric == "elapsed_s":
                ref_note_parts.append(
                    "Elapsed time is the simulation end time including the 60 s cutoff; 60 s means "
                    "the run hit the cap and is never treated as a completed download. Completion "
                    "counts and completed-only means are shown in the observed cell and in the separate "
                    "completion panel."
                )
            if section == "6.4" and metric not in {"elapsed_s", "completion_pct", "completion_count"}:
                ref_note_parts.append(
                    "All observed file runs (including incomplete runs) are included for this metric; elapsed time and completion are reported separately."
                )
            if section == "6.3" and metric == "spurious_segments":
                ref_note_parts.append(
                    "Observed spurious segments are derived approximately as duplicate_bytes / 1500 B "
                    "payload when the raw input lacks an explicit count; an explicit count is used when present."
                )
            if section == "6.3" and metric == "efficiency_pct":
                ref_note_parts.append(
                    "Observed 0% at 1e-3 when no bytes were delivered follows the paper’s zero-display "
                    "convention; physically, efficiency is undefined there (0 delivered / 0 received, 0/0)."
                )
            if section == "6.3" and metric == "received_bytes_share_pct":
                ref_note_parts.append(
                    "Observed share is a per-seed composition share: 100 × delivered_bytes / Σ "
                    "delivered_bytes across RDQ, SACK and TCP at that BER and seed. It is not a "
                    "per-protocol delivery percentage; 1e-3 has a zero denominator and is undefined."
                )
            if any("matched from" in n or "mapped from" in n for r in rows for n in r.notes):
                ref_note_parts.append(
                    "In §6.2, duplicate-byte accounting is matched to the paper’s spurious-retransmission byte metric."
                )
            ref_note = " ".join(p for p in ref_note_parts if p)

            cards_by_section[section].append(
                MetricCard(
                    section=section,
                    metric=metric,
                    rows=rows,
                    chart_svg=chart_svg,
                    chart_filename=chart_filename,
                    card_meta="",
                    legend_html=legend_html,
                    chart_note=chart_note,
                    ref_note=ref_note,
                    has_obs=has_obs,
                    has_ref=has_ref,
                    digitized=digitized,
                    display_agg=display_agg,
                    show_total_col=show_total_col,
                    has_data=bool(rows),
                )
            )

    # Write chart SVG files
    for section in SECTION_ORDER:
        for card in cards_by_section[section]:
            if card.chart_svg and card.chart_filename:
                svg_file = charts_dir / card.chart_filename
                with svg_file.open("w", encoding="utf-8") as fh:
                    fh.write('<?xml version="1.0" encoding="UTF-8"?>\n')
                    fh.write(card.chart_svg)

    # Write CSV
    # Sort comparison rows deterministically
    def csv_sort_key(r: TableRow) -> tuple:
        return (
            SECTION_ORDER.index(r.section) if r.section in SECTION_ORDER else 99,
            metric_order(r.section, r.metric),
            condition_sort_key(r),
            protocol_sort_key(r.protocol),
            r.protocol,
        )

    def metric_order(section: str, metric: str) -> tuple:
        exp = SECTION_METRICS.get(section, [])
        if metric in exp:
            return (0, exp.index(metric), metric)
        return (1, 0, metric)

    comparison_rows.sort(key=csv_sort_key)
    write_comparison_csv(out_dir, comparison_rows)

    # Build HTML
    n_input_runs = len(records)
    html_text = build_html(
        out_dir,
        cards_by_section,
        comparison_rows,
        sections_present,
        observed_counts,
        reference_counts,
        files_info,
        input_counts,
        reference_present,
        notes_html,
        warnings,
        n_input_runs,
    )
    report_path = out_dir / "report.html"
    report_path.write_text(html_text, encoding="utf-8")

    n_svg = sum(1 for s in SECTION_ORDER for c in cards_by_section[s] if c.chart_svg)
    print(
        f"Wrote {report_path}, {out_dir / 'comparison.csv'}, and {n_svg} SVG chart(s) "
        f"under {charts_dir}."
    )
    if warnings:
        print(f"{len(warnings)} input warning(s):")
        for w in warnings[:10]:
            print(f"  - {w}")
    return 0


def condition_sort_key(r: TableRow) -> tuple:
    section = r.section
    if section == "6.2":
        order = ["no-loss", "data-loss", "retransmission-loss"]
        si = order.index(r.scenario) if r.scenario in order else 99
        return (si, "")
    if section in {"6.3", "6.4"}:
        return (0 if r.ber is not None else 1, r.ber if r.ber is not None else 9e9)
    if section == "6.5":
        sc_order = ["none", "mild", "severe"]
        th_order = ["1", "3", "4"]
        si = sc_order.index(r.scenario) if r.scenario in sc_order else 99
        ti = th_order.index(r.threshold) if r.threshold in th_order else 99
        return (si, ti)
    return (r.scenario,)


def protocol_sort_key(proto: str) -> int:
    return PROTOCOL_ORDER.index(proto) if proto in PROTOCOL_ORDER else 99


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
