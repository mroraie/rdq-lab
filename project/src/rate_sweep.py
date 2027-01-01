"""Controlled first-attempt DATA packet-loss sweep for the RDQ ns-3 demo."""

import argparse
from contextlib import contextmanager
import csv
import json
from pathlib import Path
import random
import statistics
import sys
import tempfile

# Running this file directly puts src/ on sys.path; importing it from tests
# needs the explicit path so simulate and rdq resolve from the same checkout.
SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import simulate as simulate_module
from rdq import CHUNK_SIZE, DATA, SNACK
from rdq.config import CONFIG

_SWEEP = CONFIG["rate_sweep"]
CHUNKS = _SWEEP["chunks"]
PAYLOAD_BYTES = CHUNKS * CHUNK_SIZE
RATES_PERCENT = tuple(_SWEEP["rates_percent"])
SEEDS = tuple(_SWEEP["seeds"])

CSV_FIELDS = (
    "rate_percent",
    "seed",
    "case",
    "chunks",
    "payload_bytes",
    "sampled_drops",
    "drop_positions",
    "device_drops_data",
    "device_drops_snack",
    "drops_confirmed",
    "byte_equal",
    "sha256",
    "completion_delay_ms",
    "goodput_kbps",
    "goodput_bytes_per_s",
    "order_retries",
    "timeout_retries",
    "total_retries",
    "duplicates_ignored",
    "corrupted_ignored",
    "error",
)


def make_payload(n_chunks=CHUNKS, chunk_size=CHUNK_SIZE):
    """Return deterministic binary data with exactly n_chunks full chunks."""
    total = n_chunks * chunk_size
    return bytes(((index * 73) ^ (index >> 8) ^ 0x5A) & 0xFF for index in range(total))


def drop_count_for_rate(rate_percent, n_chunks=CHUNKS):
    """Return the exact integer number of drop positions for an integer rate."""
    if isinstance(rate_percent, bool) or not isinstance(rate_percent, int):
        raise ValueError("rate_percent must be an integer percentage")
    if rate_percent < 0 or rate_percent > 100:
        raise ValueError("rate_percent must be between 0 and 100")
    numerator = rate_percent * n_chunks
    if numerator % 100:
        raise ValueError(
            f"{rate_percent}% of {n_chunks} chunks is not an exact integer count"
        )
    return numerator // 100


def sample_drop_positions(rate_percent, n_chunks=CHUNKS, seed=0):
    """Sample an exact-size subset of first-attempt DATA positions.

    Each seed fixes one full random permutation of all positions. Every rate
    takes a prefix of that same permutation, so seeds are paired across rates
    and the drop sets are nested while remaining uniformly random subsets of
    the requested exact size.
    """
    count = drop_count_for_rate(rate_percent, n_chunks)
    if count == 0:
        return ()
    if count == n_chunks:
        positions = range(n_chunks)
    else:
        positions = random.Random(seed).sample(range(n_chunks), n_chunks)[:count]
    return tuple(sorted(positions))


@contextmanager
def scoped_scenario(case, rules):
    """Add one custom drop scenario, restoring simulate.scenarios afterward."""
    original = simulate_module.scenarios

    def patched(chunks):
        table = original(chunks)
        if case in table:
            raise ValueError(f"scenario {case!r} already exists")
        # Keep every existing scenario table entry; only add this trial's rules.
        table[case] = (set(rules), set())
        return table

    simulate_module.scenarios = patched
    try:
        yield
    finally:
        simulate_module.scenarios = original


def _goodput(payload_bytes, elapsed_ms):
    if elapsed_ms <= 0:
        return None, None
    seconds = elapsed_ms / 1000.0
    bytes_per_second = payload_bytes / seconds
    return bytes_per_second * 8.0 / 1000.0, bytes_per_second


def run_trial(ns, bridge, rate_percent, seed, payload, chunks, positions=None):
    """Run one real ns-3 trial and return a flat result record."""
    if positions is None:
        positions = sample_drop_positions(rate_percent, len(chunks), seed)
    rules = {(DATA, seq, 1) for seq in positions}
    case = f"loss-sweep-{rate_percent}pct-seed{seed}"

    with tempfile.TemporaryDirectory(prefix="rdq-rate-sweep-") as tmp:
        with scoped_scenario(case, rules):
            result = simulate_module.simulate(
                ns, bridge, case, payload, chunks, Path(tmp)
            )

    expected_drops = {"DATA": len(positions), "SNACK": 0}
    drops = result["device_drops"]
    drops_confirmed = drops == expected_drops
    if not drops_confirmed:
        raise RuntimeError(
            f"device drops {drops} do not match expected {expected_drops} for {case}"
        )
    if result["corrupted_sent"] or result["corrupted_ignored"]:
        raise RuntimeError(f"unexpected corruption counters for {case}")
    if not result["byte_equal"] or result["bytes"] != len(payload):
        raise RuntimeError(f"receiver bytes differ from input for {case}")

    goodput_kbps, bytes_per_second = _goodput(len(payload), result["elapsed_ms"])
    return {
        "rate_percent": rate_percent,
        "seed": seed,
        "case": case,
        "chunks": len(chunks),
        "payload_bytes": len(payload),
        "sampled_drops": len(positions),
        "drop_positions": " ".join(str(seq) for seq in positions),
        "device_drops_data": drops["DATA"],
        "device_drops_snack": drops["SNACK"],
        "drops_confirmed": drops_confirmed,
        "byte_equal": bool(result["byte_equal"]),
        "sha256": result["sha256"],
        "completion_delay_ms": result["elapsed_ms"],
        "goodput_kbps": goodput_kbps,
        "goodput_bytes_per_s": bytes_per_second,
        "order_retries": result["order_retries"],
        "timeout_retries": result["timeout_retries"],
        "total_retries": result["retries"],
        "duplicates_ignored": result["duplicates_ignored"],
        "corrupted_ignored": result["corrupted_ignored"],
        "error": "",
    }


def failure_record(rate_percent, seed, positions, error):
    return {
        "rate_percent": rate_percent,
        "seed": seed,
        "case": f"loss-sweep-{rate_percent}pct-seed{seed}",
        "chunks": CHUNKS,
        "payload_bytes": PAYLOAD_BYTES,
        "sampled_drops": len(positions),
        "drop_positions": " ".join(str(seq) for seq in positions),
        "device_drops_data": None,
        "device_drops_snack": None,
        "drops_confirmed": False,
        "byte_equal": False,
        "sha256": None,
        "completion_delay_ms": None,
        "goodput_kbps": None,
        "goodput_bytes_per_s": None,
        "order_retries": None,
        "timeout_retries": None,
        "total_retries": None,
        "duplicates_ignored": None,
        "corrupted_ignored": None,
        "error": f"{type(error).__name__}: {error}",
    }


def _numeric(values):
    return [value for value in values if value is not None]


def _stats(values):
    values = _numeric(values)
    if not values:
        return {
            "count": 0,
            "mean": None,
            "stdev": None,
            "median": None,
            "min": None,
            "max": None,
        }
    return {
        "count": len(values),
        "mean": round(statistics.mean(values), 6),
        "stdev": (
            round(statistics.stdev(values), 6) if len(values) > 1 else None
        ),
        "median": round(statistics.median(values), 6),
        "min": round(min(values), 6),
        "max": round(max(values), 6),
    }


def _succeeded(record):
    return bool(record["byte_equal"]) and not record["error"]


def summarize(records, rates=RATES_PERCENT, seeds=SEEDS):
    per_rate = []
    for rate in rates:
        rows = [row for row in records if row["rate_percent"] == rate]
        succeeded = [row for row in rows if _succeeded(row)]
        attempted = len(rows)
        success_count = len(succeeded)
        expected = drop_count_for_rate(rate, CHUNKS)
        retries = _numeric([row["total_retries"] for row in succeeded])
        per_rate.append(
            {
                "rate_percent": rate,
                "expected_drops_per_trial": expected,
                "planned_trials": len(seeds),
                "trials_attempted": attempted,
                "trials_succeeded": success_count,
                "trials_failed": attempted - success_count,
                "reliability_all_trials": (
                    round(success_count / attempted, 6) if attempted else 0.0
                ),
                "byte_equal_trials": sum(
                    1 for row in rows if bool(row["byte_equal"])
                ),
                "drops_confirmed_trials": sum(
                    1 for row in rows if bool(row["drops_confirmed"])
                ),
                "all_sampled_drop_counts_exact": all(
                    row["sampled_drops"] == expected for row in rows
                ),
                "completion_delay_ms": _stats(
                    [row["completion_delay_ms"] for row in succeeded]
                ),
                "goodput_kbps": _stats(
                    [row["goodput_kbps"] for row in succeeded]
                ),
                "goodput_bytes_per_s": _stats(
                    [row["goodput_bytes_per_s"] for row in succeeded]
                ),
                "order_retries_total": sum(
                    _numeric([row["order_retries"] for row in succeeded])
                ),
                "timeout_retries_total": sum(
                    _numeric([row["timeout_retries"] for row in succeeded])
                ),
                "total_retries_total": sum(retries),
                "mean_order_retries": (
                    round(
                        statistics.mean(
                            _numeric([row["order_retries"] for row in succeeded])
                        ),
                        6,
                    )
                    if succeeded
                    else None
                ),
                "mean_timeout_retries": (
                    round(
                        statistics.mean(
                            _numeric([row["timeout_retries"] for row in succeeded])
                        ),
                        6,
                    )
                    if succeeded
                    else None
                ),
                "mean_total_retries": (
                    round(statistics.mean(retries), 6) if retries else None
                ),
                "duplicates_ignored_total": sum(
                    _numeric([row["duplicates_ignored"] for row in succeeded])
                ),
                "corrupted_ignored_total": sum(
                    _numeric([row["corrupted_ignored"] for row in succeeded])
                ),
            }
        )

    by_key = {
        (row["rate_percent"], row["seed"]): row for row in records
    }
    paired = []
    if 0 in rates:
        for rate in rates:
            if rate == 0:
                continue
            pairs = []
            for seed in seeds:
                baseline = by_key.get((0, seed))
                trial = by_key.get((rate, seed))
                if baseline and trial and _succeeded(baseline) and _succeeded(trial):
                    pairs.append((baseline, trial))
            delay_deltas = [
                trial["completion_delay_ms"] - baseline["completion_delay_ms"]
                for baseline, trial in pairs
            ]
            goodput_deltas = [
                trial["goodput_kbps"] - baseline["goodput_kbps"]
                for baseline, trial in pairs
            ]
            retry_deltas = [
                trial["total_retries"] - baseline["total_retries"]
                for baseline, trial in pairs
            ]
            paired.append(
                {
                    "rate_percent": rate,
                    "paired_seeds": len(pairs),
                    "mean_completion_delay_delta_ms": (
                        round(statistics.mean(delay_deltas), 6)
                        if delay_deltas
                        else None
                    ),
                    "min_completion_delay_delta_ms": (
                        round(min(delay_deltas), 6) if delay_deltas else None
                    ),
                    "max_completion_delay_delta_ms": (
                        round(max(delay_deltas), 6) if delay_deltas else None
                    ),
                    "seeds_with_higher_delay": sum(
                        1 for delta in delay_deltas if delta > 0
                    ),
                    "mean_goodput_delta_kbps": (
                        round(statistics.mean(goodput_deltas), 6)
                        if goodput_deltas
                        else None
                    ),
                    "mean_total_retries_delta": (
                        round(statistics.mean(retry_deltas), 6)
                        if retry_deltas
                        else None
                    ),
                }
            )

    attempted = len(records)
    succeeded = [row for row in records if _succeeded(row)]
    return {
        "experiment": "controlled first-attempt DATA packet-loss rate sweep",
        "rates_percent": list(rates),
        "seeds": list(seeds),
        "chunks": CHUNKS,
        "chunk_bytes": CHUNK_SIZE,
        "payload_bytes": PAYLOAD_BYTES,
        "trials_planned": len(rates) * len(seeds),
        "trials_attempted": attempted,
        "trials_succeeded": len(succeeded),
        "trials_failed": attempted - len(succeeded),
        "reliability_all_trials": (
            round(len(succeeded) / attempted, 6) if attempted else 0.0
        ),
        "all_byte_equal": all(bool(row["byte_equal"]) for row in records)
        if records
        else False,
        "all_drops_confirmed": all(bool(row["drops_confirmed"]) for row in records)
        if records
        else False,
        "per_rate": per_rate,
        "overall": {
            "completion_delay_ms": _stats(
                [row["completion_delay_ms"] for row in succeeded]
            ),
            "goodput_kbps": _stats([row["goodput_kbps"] for row in succeeded]),
            "goodput_bytes_per_s": _stats(
                [row["goodput_bytes_per_s"] for row in succeeded]
            ),
            "order_retries_total": sum(
                _numeric([row["order_retries"] for row in succeeded])
            ),
            "timeout_retries_total": sum(
                _numeric([row["timeout_retries"] for row in succeeded])
            ),
            "total_retries_total": sum(
                _numeric([row["total_retries"] for row in succeeded])
            ),
        },
        "paired_vs_0_percent": paired,
    }


def write_outputs(output_dir, records, summary):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "raw.csv"
    summary_path = output_dir / "summary.json"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for record in records:
            writer.writerow({field: record.get(field) for field in CSV_FIELDS})
    summary_path.write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    return csv_path, summary_path


def run_sweep(
    ns,
    bridge,
    output_dir,
    *,
    rates=RATES_PERCENT,
    seeds=SEEDS,
    trial_runner=None,
):
    """Run every planned trial and write raw CSV plus summary JSON."""
    payload = make_payload()
    chunks = [payload[i:i + CHUNK_SIZE] for i in range(0, len(payload), CHUNK_SIZE)]
    records = []
    for rate in rates:
        for seed in seeds:
            positions = sample_drop_positions(rate, CHUNKS, seed)
            try:
                if trial_runner is None:
                    record = run_trial(
                        ns,
                        bridge,
                        rate,
                        seed,
                        payload,
                        chunks,
                        positions=positions,
                    )
                else:
                    record = trial_runner(rate, seed, payload, chunks)
                record["rate_percent"] = rate
                record["seed"] = seed
            except Exception as error:  # count every planned trial, including failures
                record = failure_record(rate, seed, positions, error)
            records.append(record)
            status = "ok" if _succeeded(record) else "FAILED"
            delay = record.get("completion_delay_ms")
            delay_text = f"{delay:.3f} ms" if delay is not None else "n/a"
            print(
                f"rate={rate:2d}% seed={seed:2d} drops={len(positions):2d} "
                f"{status} delay={delay_text}",
                flush=True,
            )
    summary = summarize(records, rates=rates, seeds=seeds)
    csv_path, summary_path = write_outputs(output_dir, records, summary)
    print(
        f"Wrote {csv_path} and {summary_path} | "
        f"reliability={summary['reliability_all_trials']:.3f} "
        f"({summary['trials_succeeded']}/{summary['trials_attempted']})",
        flush=True,
    )
    return records, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=SRC_DIR.parent / "experiments",
        help="directory for raw.csv and summary.json",
    )
    args = parser.parse_args()
    try:
        ns, bridge = simulate_module.load_ns3()
        run_sweep(ns, bridge, args.output_dir)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"rate sweep failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
