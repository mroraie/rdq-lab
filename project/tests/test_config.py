"""Tests for the centralized JSON settings loader and validation."""

import copy
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SRC = PROJECT / "src"
sys.path.insert(0, str(SRC))

from rdq import CHUNK_SIZE, MAX_RETRIES, RTO_NS, WINDOW, make_demo_input
from rdq.config import (
    CONFIG,
    DEFAULT_CONFIG,
    ConfigError,
    load_config,
    simulator_hosts,
    validate_config,
)


def demo_stream():
    return b"".join(
        sha256(index.to_bytes(4, "big")).digest() for index in range(367)
    )


class DefaultConfigTests(unittest.TestCase):
    def test_json_matches_built_in_defaults(self):
        self.assertEqual(CONFIG, DEFAULT_CONFIG)
        self.assertEqual(load_config(SRC / "config.json"), DEFAULT_CONFIG)

    def test_defaults_preserve_existing_protocol_and_server_limits(self):
        self.assertEqual(CHUNK_SIZE, 1024)
        self.assertEqual(WINDOW, 4)
        self.assertEqual(RTO_NS, 60_000_000)
        self.assertEqual(MAX_RETRIES, 8)
        self.assertEqual(simulator_hosts(), ("10.1.1.1", "10.1.1.2"))
        self.assertEqual(CONFIG["server"]["max_input_bytes"], 4 * 1024 * 1024)
        self.assertEqual(CONFIG["server"]["max_body_bytes"], 6 * 1024 * 1024)
        self.assertEqual(CONFIG["server"]["max_active_runs"], 3)

    def test_demo_input_is_exact_reproducible_prefix(self):
        expected = demo_stream()
        self.assertEqual(len(expected), 11_744)
        self.assertEqual(make_demo_input(), expected)
        altered = copy.deepcopy(DEFAULT_CONFIG)
        altered["demo"]["input_bytes"] = 10_000
        validate_config(altered)
        self.assertEqual(make_demo_input(altered), expected[:10_000])


class ValidationTests(unittest.TestCase):
    def assert_invalid(self, mutate):
        data = copy.deepcopy(DEFAULT_CONFIG)
        mutate(data)
        with self.assertRaises(ConfigError):
            validate_config(data)

    def test_rejects_bad_types_ranges_and_missing_keys(self):
        cases = {
            "bool chunk": lambda d: d["protocol"].__setitem__("chunk_size", True),
            "zero window": lambda d: d["protocol"].__setitem__("window", 0),
            "huge window": lambda d: d["protocol"].__setitem__("window", 10_000),
            "negative retries": lambda d: d["protocol"].__setitem__("max_retries", -1),
            "zero rate": lambda d: d["simulation"]["link"].__setitem__("data_rate_mbps", 0),
            "negative delay": lambda d: d["simulation"]["link"].__setitem__("delay_ms", -1),
            "bad start": lambda d: d["simulation"].__setitem__("start_ms", -1),
            "duplicate ports": lambda d: d["simulation"].__setitem__("ports", [9000, 9000]),
            "zero active": lambda d: d["server"].__setitem__("max_active_runs", 0),
            "short run id": lambda d: d["server"].__setitem__("run_id_bytes", 1),
            "duplicate seed": lambda d: d["rate_sweep"].__setitem__("seeds", [0, 0]),
            "bool rate": lambda d: d["rate_sweep"].__setitem__("rates_percent", [0, True]),
            "unknown key": lambda d: d["protocol"].__setitem__("extra", 1),
            "missing key": lambda d: d["server"].pop("port"),
        }
        for name, mutate in cases.items():
            with self.subTest(name=name):
                self.assert_invalid(mutate)

    def test_rejects_bad_relations(self):
        cases = {
            "chunk vs mtu": lambda d: d["protocol"].__setitem__("chunk_size", 1500),
            "rto ordering": lambda d: d["protocol"]["rto"].update(
                {"min_ms": 100, "initial_ms": 60, "max_ms": 90}
            ),
            "rto weights": lambda d: d["protocol"]["rto"].__setitem__(
                "srtt_gain", 0.5
            ),
            "gap ordering": lambda d: d["protocol"]["gap_threshold"].__setitem__(
                "recovery", 4
            ),
            "hash block size": lambda d: d["demo"].__setitem__(
                "digest_block_bytes", 16
            ),
            "counter capacity": lambda d: d["demo"].update(
                {"counter_bytes": 1, "counter_start": 255}
            ),
            "demo vs server cap": lambda d: d["demo"].__setitem__(
                "input_bytes", d["server"]["max_input_bytes"] + 1
            ),
            "sweep exact drops": lambda d: d["rate_sweep"].update(
                {"chunks": 50, "rates_percent": [0, 5, 10, 20]}
            ),
            "server body vs input": lambda d: d["server"].__setitem__(
                "max_body_bytes", 5_000_000
            ),
            "network base": lambda d: d["simulation"]["network"].__setitem__(
                "base", "10.1.1.1"
            ),
            "network size": lambda d: d["simulation"]["network"].__setitem__(
                "mask", "255.255.255.254"
            ),
        }
        for name, mutate in cases.items():
            with self.subTest(name=name):
                self.assert_invalid(mutate)


class IsolatedConfigTests(unittest.TestCase):
    def run_python(self, path, code, cwd):
        result = subprocess.run(
            [sys.executable, "-B", "-c", code, str(path)],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        return result

    def test_altered_config_changes_behavior_in_isolated_copy(self):
        with tempfile.TemporaryDirectory(prefix="rdq-config-proof-") as tmp:
            copy_root = Path(tmp)
            target = copy_root / "src"
            shutil.copytree(
                SRC, target, ignore=shutil.ignore_patterns("__pycache__")
            )
            config_path = target / "config.json"
            config = json.loads(config_path.read_text(encoding="utf-8"))
            config["protocol"].update(
                {"chunk_size": 512, "window": 2, "max_retries": 5}
            )
            config["protocol"]["rto"].update(
                {"initial_ms": 75, "min_ms": 50, "max_ms": 500}
            )
            config["protocol"]["gap_threshold"]["open"] = 2
            config["simulation"]["start_ms"] = 2
            config["simulation"]["link"].update(
                {"data_rate_mbps": 7, "delay_ms": 3}
            )
            config["simulation"]["ports"] = [9100, 9101]
            config["demo"]["input_bytes"] = 8192
            config["rate_sweep"].update(
                {"chunks": 50, "rates_percent": [0, 20], "seeds": [0, 1]}
            )
            config["server"].update(
                {
                    "port": 9090,
                    "max_input_bytes": 1048576,
                    "max_body_bytes": 2097152,
                    "max_active_runs": 2,
                    "min_free_disk_bytes": 64 * 1024 * 1024,
                }
            )
            config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")

            code = """
import sys
sys.path.insert(0, sys.argv[1])
from hashlib import sha256
import rdq
from rdq.config import simulator_hosts
from rdq import (
    CHUNK_SIZE, GAP_THRESHOLD_OPEN, MAX_RETRIES, RTO_MAX_NS, RTO_MIN_NS,
    RTO_NS, SNACK, WINDOW, Receiver, make_demo_input,
)
assert (CHUNK_SIZE, WINDOW, MAX_RETRIES) == (512, 2, 5)
assert (RTO_NS, RTO_MIN_NS, RTO_MAX_NS) == (75_000_000, 50_000_000, 500_000_000)
assert GAP_THRESHOLD_OPEN == 2
assert simulator_hosts() == ("10.1.1.1", "10.1.1.2")
assert len(make_demo_input()) == 8192
expected = b"".join(sha256(i.to_bytes(4, "big")).digest() for i in range(256))
assert make_demo_input() == expected

sent = []
receiver = Receiver(4096, lambda *args: sent.append(args), lambda: 0,
                    lambda delay: None, lambda message: None)
receiver.start()
assert len(sent) == 2
assert all(kind == SNACK and attempt == 1 for kind, seq, attempt in sent)
assert [seq for kind, seq, attempt in sent] == [0, 1]

from simulation.topology import LINK_DATA_RATE, LINK_DELAY, PORTS, START_MS
assert START_MS == 2
assert (LINK_DATA_RATE, LINK_DELAY) == ("7Mbps", "3ms")
assert PORTS == (9100, 9101)

import rate_sweep
assert rate_sweep.CHUNKS == 50
assert rate_sweep.PAYLOAD_BYTES == 50 * 512
assert rate_sweep.RATES_PERCENT == (0, 20)
assert rate_sweep.SEEDS == (0, 1)
assert len(rate_sweep.make_payload()) == 50 * 512

import server
configuration = server.configuration()
assert configuration["max_input_bytes"] == 1048576
assert configuration["protocol"] == {
    "chunk_size": 512, "window": 2, "rto_ms": 75.0, "max_retries": 5,
}
assert configuration["link"] == {
    "data_rate": "7 Mbps", "delay": "3 ms",
    "sender": "10.1.1.1:9100", "receiver": "10.1.1.2:9101",
}
assert (server.MAX_ACTIVE_RUNS, server.MIN_FREE_DISK_BYTES) == (
    2, 64 * 1024 * 1024,
)
print("altered config proof passed")
"""
            result = self.run_python(target, code, copy_root)
            self.assertIn("altered config proof passed", result.stdout)

    def test_invalid_config_fails_at_import_in_isolated_copy(self):
        with tempfile.TemporaryDirectory(prefix="rdq-config-invalid-") as tmp:
            copy_root = Path(tmp)
            target = copy_root / "src"
            shutil.copytree(
                SRC, target, ignore=shutil.ignore_patterns("__pycache__")
            )
            config_path = target / "config.json"
            config = json.loads(config_path.read_text(encoding="utf-8"))
            config["protocol"]["chunk_size"] = 1500
            config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    "import sys; sys.path.insert(0, sys.argv[1]); import rdq",
                    str(target),
                ],
                cwd=str(copy_root),
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("chunk_size plus header exceeds", result.stderr)

    def test_rdq_imports_standalone_without_external_modules_or_config(self):
        with tempfile.TemporaryDirectory(prefix="rdq-standalone-") as tmp:
            root = Path(tmp)
            shutil.copytree(
                SRC / "rdq",
                root / "rdq",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            self.assertFalse((root / "config.json").exists())
            code = """
import sys
sys.path.insert(0, sys.argv[1])
import rdq
from rdq import CHUNK_SIZE, WINDOW, RTO_NS, Receiver, encode_packet, decode_packet
assert (CHUNK_SIZE, WINDOW, RTO_NS) == (1024, 4, 60_000_000)
raw = encode_packet(rdq.DATA, 1, 1, b"payload")
assert decode_packet(raw) == (rdq.DATA, 1, 1, b"payload")
print("standalone import passed")
"""
            result = self.run_python(root, code, root)
            self.assertIn("standalone import passed", result.stdout)


if __name__ == "__main__":
    unittest.main()
