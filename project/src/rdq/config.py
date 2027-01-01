"""Load, validate, and expose the centralized RDQ JSON settings.

The settings file lives beside the source tree at ``src/config.json``.  Only
the Python standard library is used.  When the ``rdq`` package is copied
standalone without that file, the built-in defaults below are used instead so
the protocol package remains importable on its own.
"""

from __future__ import annotations

import copy
import hashlib
import ipaddress
import json
import math
from pathlib import Path


CONFIG_PATH = Path(__file__).resolve().parents[1] / "config.json"

_HEADER_BYTES = 21
_IP_UDP_OVERHEAD_BYTES = 28
_HARD_MAX_INPUT_BYTES = 64 * 1024 * 1024
_HARD_MAX_BODY_BYTES = 128 * 1024 * 1024
_HARD_MAX_PAYLOAD_BYTES = 64 * 1024 * 1024
_HARD_MAX_TRIALS = 10_000
_HARD_MAX_FREE_DISK = 1024 ** 4  # 1 TiB

DEFAULT_CONFIG = {
    "protocol": {
        "packet_types": {"snack": 1, "data": 2},
        "ack_none": 4294967295,
        "chunk_size": 1024,
        "window": 4,
        "max_retries": 8,
        "rto": {
            "initial_ms": 60,
            "min_ms": 60,
            "max_ms": 1000,
            "granularity_ms": 1,
            "srtt_gain": 0.875,
            "srtt_sample_gain": 0.125,
            "rttvar_gain": 0.75,
            "rttvar_sample_gain": 0.25,
            "variance_multiplier": 4.0,
            "initial_variance_divisor": 2.0,
        },
        "gap_threshold": {"open": 3, "recovery": 1},
        "timeout": {"all_retry_after": 2},
    },
    "simulation": {
        "start_ms": 1,
        "link": {
            "data_rate_mbps": 5,
            "delay_ms": 2,
            "mtu_bytes": 1500,
        },
        "network": {"base": "10.1.1.0", "mask": "255.255.255.0"},
        "ports": [9000, 9001],
    },
    "demo": {
        "input_bytes": 11744,
        "hash": "sha256",
        "digest_block_bytes": 32,
        "counter_bytes": 4,
        "counter_start": 0,
    },
    "rate_sweep": {
        "chunks": 100,
        "rates_percent": [0, 5, 10, 20],
        "seeds": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    },
    "server": {
        "host": "127.0.0.1",
        "port": 8080,
        "max_input_bytes": 4194304,
        "max_body_bytes": 6291456,
        "max_active_runs": 3,
        "min_free_disk_bytes": 805306368,
        "run_id_bytes": 6,
    },
}


class ConfigError(ValueError):
    """Raised when config.json is missing fields or fails validation."""


def _mapping(value, path, keys):
    if not isinstance(value, dict):
        raise ConfigError(f"{path} must be an object")
    missing = [key for key in keys if key not in value]
    extra = sorted(key for key in value if key not in keys)
    if missing:
        raise ConfigError(f"{path} missing keys: {', '.join(missing)}")
    if extra:
        raise ConfigError(f"{path} has unknown keys: {', '.join(extra)}")
    return value


def _int(value, path, minimum, maximum):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{path} must be an integer")
    if value < minimum or value > maximum:
        raise ConfigError(f"{path} must be between {minimum} and {maximum}")
    return value


def _number(value, path, minimum, maximum, *, inclusive_min=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{path} must be a number")
    if not math.isfinite(float(value)):
        raise ConfigError(f"{path} must be finite")
    if (value < minimum) if inclusive_min else (value <= minimum):
        raise ConfigError(f"{path} must be greater than {minimum}")
    if value > maximum:
        raise ConfigError(f"{path} must be at most {maximum}")
    return float(value)


def _string(value, path):
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{path} must be a non-empty string")
    if len(value) > 255 or any(character.isspace() or not character.isprintable()
                               for character in value):
        raise ConfigError(f"{path} must be a single printable token")
    return value


def _unique_ints(value, path, minimum, maximum, limit):
    if not isinstance(value, list):
        raise ConfigError(f"{path} must be an array")
    if not value or len(value) > limit:
        raise ConfigError(f"{path} must contain between 1 and {limit} values")
    result = []
    for index, item in enumerate(value):
        number = _int(item, f"{path}[{index}]", minimum, maximum)
        if number in result:
            raise ConfigError(f"{path} must not contain duplicates")
        result.append(number)
    if any(left >= right for left, right in zip(result, result[1:])):
        raise ConfigError(f"{path} must be strictly increasing")
    return result


def _validate_protocol(protocol, simulation):
    _mapping(
        protocol,
        "protocol",
        ("packet_types", "ack_none", "chunk_size", "window", "max_retries",
         "rto", "gap_threshold", "timeout"),
    )
    types = _mapping(protocol["packet_types"], "protocol.packet_types", ("snack", "data"))
    snack = _int(types["snack"], "protocol.packet_types.snack", 1, 255)
    data = _int(types["data"], "protocol.packet_types.data", 1, 255)
    if snack == data:
        raise ConfigError("protocol.packet_types values must differ")
    _int(protocol["ack_none"], "protocol.ack_none", 0, 0xFFFFFFFF)

    chunk_size = _int(protocol["chunk_size"], "protocol.chunk_size", 1, 65507)
    _int(protocol["window"], "protocol.window", 1, 1024)
    _int(protocol["max_retries"], "protocol.max_retries", 0, 255)

    rto = _mapping(
        protocol["rto"],
        "protocol.rto",
        ("initial_ms", "min_ms", "max_ms", "granularity_ms", "srtt_gain",
         "srtt_sample_gain", "rttvar_gain", "rttvar_sample_gain",
         "variance_multiplier", "initial_variance_divisor"),
    )
    initial = _number(rto["initial_ms"], "protocol.rto.initial_ms", 0, 3_600_000)
    minimum = _number(rto["min_ms"], "protocol.rto.min_ms", 0, 3_600_000)
    maximum = _number(rto["max_ms"], "protocol.rto.max_ms", 0, 3_600_000)
    granularity = _number(
        rto["granularity_ms"], "protocol.rto.granularity_ms", 0, 60_000
    )
    if minimum > maximum:
        raise ConfigError("protocol.rto.min_ms must not exceed protocol.rto.max_ms")
    if not minimum <= initial <= maximum:
        raise ConfigError(
            "protocol.rto.initial_ms must be between min_ms and max_ms"
        )
    for name, value in (("initial_ms", initial), ("min_ms", minimum),
                        ("max_ms", maximum), ("granularity_ms", granularity)):
        if round(value * 1_000_000) <= 0:
            raise ConfigError(f"protocol.rto.{name} is below one nanosecond")

    srtt_gain = _number(rto["srtt_gain"], "protocol.rto.srtt_gain", 0, 1)
    srtt_sample = _number(
        rto["srtt_sample_gain"], "protocol.rto.srtt_sample_gain", 0, 1
    )
    rttvar_gain = _number(rto["rttvar_gain"], "protocol.rto.rttvar_gain", 0, 1)
    rttvar_sample = _number(
        rto["rttvar_sample_gain"], "protocol.rto.rttvar_sample_gain", 0, 1
    )
    if abs(srtt_gain + srtt_sample - 1.0) > 1e-9:
        raise ConfigError("protocol.rto srtt gains must sum to 1")
    if abs(rttvar_gain + rttvar_sample - 1.0) > 1e-9:
        raise ConfigError("protocol.rto rttvar gains must sum to 1")
    _number(rto["variance_multiplier"], "protocol.rto.variance_multiplier", 0, 100)
    _number(
        rto["initial_variance_divisor"],
        "protocol.rto.initial_variance_divisor",
        0,
        100,
    )

    gap = _mapping(
        protocol["gap_threshold"], "protocol.gap_threshold", ("open", "recovery")
    )
    open_threshold = _int(gap["open"], "protocol.gap_threshold.open", 1, 10_000)
    recovery_threshold = _int(
        gap["recovery"], "protocol.gap_threshold.recovery", 1, 10_000
    )
    if recovery_threshold > open_threshold:
        raise ConfigError(
            "protocol.gap_threshold.recovery must not exceed open threshold"
        )
    timeout = _mapping(protocol["timeout"], "protocol.timeout", ("all_retry_after",))
    _int(timeout["all_retry_after"], "protocol.timeout.all_retry_after", 1, 1000)

    mtu = simulation["link"]["mtu_bytes"]
    max_datagram = _HEADER_BYTES + chunk_size
    if max_datagram > mtu - _IP_UDP_OVERHEAD_BYTES:
        raise ConfigError(
            "protocol.chunk_size plus header exceeds simulation.link.mtu_bytes"
        )


def _validate_simulation(simulation):
    _mapping(simulation, "simulation", ("start_ms", "link", "network", "ports"))
    _int(simulation["start_ms"], "simulation.start_ms", 0, 3_600_000)

    link = _mapping(
        simulation["link"], "simulation.link",
        ("data_rate_mbps", "delay_ms", "mtu_bytes"),
    )
    _number(link["data_rate_mbps"], "simulation.link.data_rate_mbps", 0, 1_000_000)
    _number(link["delay_ms"], "simulation.link.delay_ms", 0, 3_600_000)
    _int(link["mtu_bytes"], "simulation.link.mtu_bytes", 576, 65535)

    network = _mapping(
        simulation["network"], "simulation.network", ("base", "mask")
    )
    base = _string(network["base"], "simulation.network.base")
    mask = _string(network["mask"], "simulation.network.mask")
    try:
        parsed = ipaddress.IPv4Network(f"{base}/{mask}", strict=True)
    except ValueError as error:
        raise ConfigError(f"simulation.network is not a valid IPv4 network: {error}") from error
    if parsed.num_addresses < 4:
        raise ConfigError("simulation.network must provide two usable host addresses")
    _string(mask, "simulation.network.mask")

    ports = simulation["ports"]
    if not isinstance(ports, list) or len(ports) != 2:
        raise ConfigError("simulation.ports must be an array of two ports")
    sender_port = _int(ports[0], "simulation.ports[0]", 1, 65535)
    receiver_port = _int(ports[1], "simulation.ports[1]", 1, 65535)
    if sender_port == receiver_port:
        raise ConfigError("simulation.ports entries must differ")


def _validate_demo(demo, server):
    _mapping(
        demo,
        "demo",
        ("input_bytes", "hash", "digest_block_bytes", "counter_bytes",
         "counter_start"),
    )
    input_bytes = _int(
        demo["input_bytes"], "demo.input_bytes", 1, _HARD_MAX_INPUT_BYTES
    )
    hash_name = _string(demo["hash"], "demo.hash").lower()
    try:
        digest_size = hashlib.new(hash_name).digest_size
    except (ValueError, TypeError) as error:
        raise ConfigError(f"demo.hash is not a supported hash: {error}") from error
    block = _int(demo["digest_block_bytes"], "demo.digest_block_bytes", 1, 1024)
    if block != digest_size:
        raise ConfigError(
            "demo.digest_block_bytes must equal the selected hash digest size"
        )
    counter_bytes = _int(demo["counter_bytes"], "demo.counter_bytes", 1, 8)
    counter_start = _int(
        demo["counter_start"], "demo.counter_start", 0, (1 << 64) - 1
    )
    blocks = (input_bytes + block - 1) // block
    if counter_start + blocks > (1 << (8 * counter_bytes)):
        raise ConfigError("demo counter range cannot represent all digest blocks")
    if input_bytes > server["max_input_bytes"]:
        raise ConfigError("demo.input_bytes must not exceed server.max_input_bytes")


def _validate_rate_sweep(sweep, chunk_size):
    _mapping(sweep, "rate_sweep", ("chunks", "rates_percent", "seeds"))
    chunks = _int(sweep["chunks"], "rate_sweep.chunks", 1, 65536)
    if chunks * chunk_size > _HARD_MAX_PAYLOAD_BYTES:
        raise ConfigError("rate_sweep payload exceeds the payload size limit")
    rates = _unique_ints(
        sweep["rates_percent"], "rate_sweep.rates_percent", 0, 100, 32
    )
    for rate in rates:
        if (rate * chunks) % 100:
            raise ConfigError(
                "rate_sweep.rates_percent must yield exact integer drop counts"
            )
    seeds = _unique_ints(
        sweep["seeds"], "rate_sweep.seeds", 0, 0xFFFFFFFF, 1000
    )
    if len(rates) * len(seeds) > _HARD_MAX_TRIALS:
        raise ConfigError("rate_sweep plans more than the maximum trial count")


def _validate_server(server):
    _mapping(
        server,
        "server",
        ("host", "port", "max_input_bytes", "max_body_bytes",
         "max_active_runs", "min_free_disk_bytes", "run_id_bytes"),
    )
    _string(server["host"], "server.host")
    _int(server["port"], "server.port", 1, 65535)
    max_input = _int(
        server["max_input_bytes"], "server.max_input_bytes", 1, _HARD_MAX_INPUT_BYTES
    )
    max_body = _int(
        server["max_body_bytes"], "server.max_body_bytes", 1, _HARD_MAX_BODY_BYTES
    )
    encoded = 4 * ((max_input + 2) // 3)
    if max_body < encoded + 1024:
        raise ConfigError(
            "server.max_body_bytes must cover base64 input plus request overhead"
        )
    _int(server["max_active_runs"], "server.max_active_runs", 1, 16)
    _int(
        server["min_free_disk_bytes"],
        "server.min_free_disk_bytes",
        1,
        _HARD_MAX_FREE_DISK,
    )
    _int(server["run_id_bytes"], "server.run_id_bytes", 4, 32)


def validate_config(config):
    """Validate a decoded settings object and return it unchanged."""
    _mapping(
        config,
        "config",
        ("protocol", "simulation", "demo", "rate_sweep", "server"),
    )
    _mapping(
        config["simulation"],
        "simulation",
        ("start_ms", "link", "network", "ports"),
    )
    _validate_simulation(config["simulation"])
    _mapping(
        config["server"],
        "server",
        ("host", "port", "max_input_bytes", "max_body_bytes",
         "max_active_runs", "min_free_disk_bytes", "run_id_bytes"),
    )
    _validate_server(config["server"])
    _validate_protocol(config["protocol"], config["simulation"])
    _validate_demo(config["demo"], config["server"])
    _validate_rate_sweep(
        config["rate_sweep"], config["protocol"]["chunk_size"]
    )
    return config


def load_config(path=None):
    """Read and validate config.json, or use built-in defaults if standalone."""
    source = CONFIG_PATH if path is None else Path(path)
    if source.exists():
        try:
            data = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ConfigError(f"could not read {source}: {error}") from error
        if not isinstance(data, dict):
            raise ConfigError("config.json must contain a JSON object")
        return validate_config(data)
    if path is not None:
        raise ConfigError(f"configuration file not found: {source}")
    return copy.deepcopy(DEFAULT_CONFIG)


CONFIG = load_config()


def simulator_network(config=None):
    """Return the validated IPv4 network for the simulated link."""
    settings = config or CONFIG
    network = settings["simulation"]["network"]
    return ipaddress.IPv4Network(
        f"{network['base']}/{network['mask']}", strict=True
    )


def simulator_hosts(config=None):
    """Return the sender and receiver IPv4 addresses assigned by ns-3."""
    network = simulator_network(config)
    return str(network[1]), str(network[2])


def make_demo_input(config=None):
    """Generate the deterministic demo input as a prefix of digest blocks."""
    settings = (config or CONFIG)["demo"]
    block = settings["digest_block_bytes"]
    total = settings["input_bytes"]
    count = (total + block - 1) // block
    start = settings["counter_start"]
    width = settings["counter_bytes"]
    hash_name = settings["hash"].lower()
    stream = b"".join(
        hashlib.new(hash_name, (start + index).to_bytes(width, "big")).digest()
        for index in range(count)
    )
    return stream[:total]
