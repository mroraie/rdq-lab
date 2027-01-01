"""Tests for the controlled rate sweep helpers and trial accounting."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import rate_sweep
import simulate as simulate_module
from core import DATA, SNACK


def fake_success_record(rate, seed, positions, delay_ms=123.0):
    record = rate_sweep.failure_record(rate, seed, positions, "")
    record.update(
        {
            "device_drops_data": len(positions),
            "device_drops_snack": 0,
            "drops_confirmed": True,
            "byte_equal": True,
            "sha256": "fake",
            "completion_delay_ms": delay_ms,
            "goodput_kbps": rate_sweep._goodput(rate_sweep.PAYLOAD_BYTES, delay_ms)[0],
            "goodput_bytes_per_s": rate_sweep._goodput(
                rate_sweep.PAYLOAD_BYTES, delay_ms
            )[1],
            "order_retries": len(positions),
            "timeout_retries": 0,
            "total_retries": len(positions),
            "duplicates_ignored": 0,
            "corrupted_ignored": 0,
            "error": "",
        }
    )
    return record


class SamplingTests(unittest.TestCase):
    def test_exact_drop_counts(self):
        self.assertEqual(
            [rate_sweep.drop_count_for_rate(rate, 100) for rate in (0, 5, 10, 20)],
            [0, 5, 10, 20],
        )
        self.assertEqual(rate_sweep.drop_count_for_rate(1, 100), 1)
        with self.assertRaises(ValueError):
            rate_sweep.drop_count_for_rate(1, 7)
        with self.assertRaises(ValueError):
            rate_sweep.drop_count_for_rate(5, 7)

    def test_paired_nested_samples_have_exact_sizes(self):
        for seed in (0, 1, 2):
            samples = {
                rate: rate_sweep.sample_drop_positions(rate, 100, seed)
                for rate in (0, 5, 10, 20)
            }
            self.assertEqual(
                {rate: len(positions) for rate, positions in samples.items()},
                {0: 0, 5: 5, 10: 10, 20: 20},
            )
            self.assertEqual(samples[0], ())
            self.assertTrue(set(samples[5]) <= set(samples[10]))
            self.assertTrue(set(samples[10]) <= set(samples[20]))
            for positions in samples.values():
                self.assertEqual(len(set(positions)), len(positions))
                self.assertTrue(all(0 <= seq < 100 for seq in positions))
        self.assertEqual(
            rate_sweep.sample_drop_positions(5, 100, 0),
            rate_sweep.sample_drop_positions(5, 100, 0),
        )
        self.assertNotEqual(
            rate_sweep.sample_drop_positions(20, 100, 0),
            rate_sweep.sample_drop_positions(20, 100, 1),
        )


class ScenarioScopeTests(unittest.TestCase):
    def test_custom_scenario_is_scoped_and_restored(self):
        original = simulate_module.scenarios
        chunks = [b"a", b"b"]
        original_table = original(chunks)
        rules = {(DATA, 0, 1)}

        with rate_sweep.scoped_scenario("custom-trial", rules):
            table = simulate_module.scenarios(chunks)
            self.assertEqual(table["custom-trial"], (rules, set()))
            for name, value in original_table.items():
                self.assertEqual(table[name], value)
        self.assertIs(simulate_module.scenarios, original)

        with self.assertRaises(RuntimeError):
            with rate_sweep.scoped_scenario("raising-trial", rules):
                raise RuntimeError("boom")
        self.assertIs(simulate_module.scenarios, original)


class TrialWrapperTests(unittest.TestCase):
    def test_run_trial_uses_scoped_rules_and_cleans_tempdir(self):
        payload = rate_sweep.make_payload()
        chunks = [
            payload[index:index + rate_sweep.CHUNK_SIZE]
            for index in range(0, len(payload), rate_sweep.CHUNK_SIZE)
        ]
        self.assertEqual(len(chunks), 100)
        self.assertEqual(len(payload), 100 * 1024)
        captured = {}

        def fake_simulate(ns, bridge, case, original, run_chunks, output_dir):
            rules, corrupt_rules = simulate_module.scenarios(run_chunks)[case]
            captured.update(
                {
                    "case": case,
                    "rules": rules,
                    "corrupt_rules": corrupt_rules,
                    "output_dir": Path(output_dir),
                    "original_is_payload": original is payload,
                    "chunk_count": len(run_chunks),
                    "output_exists": Path(output_dir).is_dir(),
                }
            )
            return {
                "device_drops": {
                    "SNACK": 0,
                    "DATA": sum(kind == DATA for kind, _, _ in rules),
                },
                "corrupted_sent": 0,
                "corrupted_ignored": 0,
                "byte_equal": True,
                "bytes": len(original),
                "elapsed_ms": 100.0,
                "sha256": "fake-sha256",
                "order_retries": 5,
                "timeout_retries": 0,
                "retries": 5,
                "duplicates_ignored": 0,
            }

        original_scenarios = simulate_module.scenarios
        with mock.patch.object(simulate_module, "simulate", fake_simulate):
            record = rate_sweep.run_trial(
                object(), object(), 5, 0, payload, chunks
            )
        self.assertEqual(len(captured["rules"]), 5)
        self.assertEqual(captured["corrupt_rules"], set())
        self.assertTrue(all(kind == DATA and attempt == 1
                            for kind, _, attempt in captured["rules"]))
        self.assertTrue({seq for _, seq, _ in captured["rules"]}
                        <= set(range(100)))
        self.assertTrue(captured["original_is_payload"])
        self.assertEqual(captured["chunk_count"], 100)
        self.assertTrue(captured["output_exists"])
        self.assertTrue(captured["output_dir"].name.startswith("rdq-rate-sweep-"))
        self.assertFalse(captured["output_dir"].exists())
        self.assertIs(simulate_module.scenarios, original_scenarios)
        self.assertTrue(record["byte_equal"])
        self.assertTrue(record["drops_confirmed"])
        self.assertEqual(record["device_drops_data"], 5)
        self.assertEqual(record["completion_delay_ms"], 100.0)
        self.assertEqual(record["total_retries"], 5)
        self.assertEqual(record["sampled_drops"], 5)


class SweepTests(unittest.TestCase):
    def test_sweep_counts_failed_trial_in_reliability_and_outputs(self):
        out_dir = Path(tempfile.mkdtemp(prefix="rate-sweep-test-"))
        try:
            def runner(rate, seed, payload, chunks):
                positions = rate_sweep.sample_drop_positions(rate, len(chunks), seed)
                if rate == 5 and seed == 1:
                    raise RuntimeError("simulated trial failure")
                return fake_success_record(rate, seed, positions, 100.0 + rate)

            records, summary = rate_sweep.run_sweep(
                None,
                None,
                out_dir,
                rates=(0, 5),
                seeds=(0, 1),
                trial_runner=runner,
            )
            self.assertEqual(len(records), 4)
            self.assertEqual(summary["trials_planned"], 4)
            self.assertEqual(summary["trials_attempted"], 4)
            self.assertEqual(summary["trials_succeeded"], 3)
            self.assertEqual(summary["trials_failed"], 1)
            self.assertEqual(summary["reliability_all_trials"], 0.75)
            self.assertFalse(summary["all_byte_equal"])
            self.assertFalse(summary["all_drops_confirmed"])
            by_rate = {item["rate_percent"]: item for item in summary["per_rate"]}
            self.assertEqual(by_rate[0]["reliability_all_trials"], 1.0)
            self.assertEqual(by_rate[5]["trials_attempted"], 2)
            self.assertEqual(by_rate[5]["trials_succeeded"], 1)
            self.assertEqual(by_rate[5]["reliability_all_trials"], 0.5)
            self.assertEqual(by_rate[5]["trials_failed"], 1)
            self.assertTrue(by_rate[0]["all_sampled_drop_counts_exact"])
            self.assertIn("error", records[3])
            self.assertIn("simulated trial failure", records[3]["error"])

            csv_lines = (out_dir / "raw.csv").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(csv_lines), 5)
            header = csv_lines[0].split(",")
            self.assertIn("completion_delay_ms", header)
            self.assertIn("drop_positions", header)
            saved = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["trials_attempted"], 4)
            self.assertEqual(len(saved["per_rate"]), 2)
        finally:
            for child in out_dir.iterdir():
                child.unlink()
            out_dir.rmdir()


if __name__ == "__main__":
    unittest.main()
