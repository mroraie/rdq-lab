"""Run the RDQ file transfer over two ns-3 UDP endpoints."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

from rdq import (
    ACK_NONE,
    CHUNK_SIZE,
    Receiver,
    Sender,
)
from simulation.channel import BINDINGS, FaultChannel, drain, load_ns3
from simulation.metrics import (
    build_result,
    expected_device_drops,
    trace_line,
)
from simulation.scenarios import CASES, duplicate_sequence, scenarios
from simulation.topology import PORTS, START_MS, START_NS, create_topology


def simulate(ns, bridge, case, original, chunks, output_dir):
    trace = []
    rules, corrupt_rules = scenarios(chunks)[case]
    duplicate_seq = duplicate_sequence(case, chunks)
    timer = None
    sender = None
    receiver = None

    def now():
        return ns.Simulator.Now().GetNanoSeconds()

    def log(message):
        trace.append(trace_line(now(), message, sender, receiver))

    def set_timer(delay_ns):
        nonlocal timer
        if timer is not None:
            ns.Simulator.Remove(timer)
            timer = None
        if delay_ns is not None:
            timer = bridge.Schedule(ns.NanoSeconds(delay_ns), timer_callback)

    def handle_timeout():
        nonlocal timer
        timer = None
        receiver.timeout()

    channel = FaultChannel(bridge, rules, corrupt_rules, duplicate_seq, log)

    try:
        topology = create_topology(ns, bridge)
        sockets = topology.sockets

        def sender_wire_send(kind, seq, attempt, payload=b"", timestamp=0,
                             cumulative_ack=ACK_NONE):
            channel.send(
                sockets[0],
                kind,
                seq,
                attempt,
                payload,
                timestamp,
                cumulative_ack,
            )

        def receiver_wire_send(kind, seq, attempt, payload=b"", timestamp=0,
                               cumulative_ack=ACK_NONE):
            channel.send(
                sockets[1],
                kind,
                seq,
                attempt,
                payload,
                timestamp,
                cumulative_ack,
            )

        sender = Sender(
            chunks,
            lambda *args: channel.send(sockets[0], *args),
            log,
            wire_send=sender_wire_send,
        )
        receiver = Receiver(
            len(original),
            lambda *args: channel.send(sockets[1], *args),
            now,
            set_timer,
            log,
            wire_send=receiver_wire_send,
        )
        start_callback = receiver.start
        timer_callback = handle_timeout

        def receive_snack():
            drain(sockets[0], sender)

        def receive_data():
            drain(sockets[1], receiver)

        bridge.OnReceive(sockets[0], receive_snack)
        bridge.OnReceive(sockets[1], receive_data)
        bridge.Schedule(ns.MilliSeconds(START_MS), start_callback)
        ns.Simulator.Run()
        drops = {"SNACK": topology.loss_models[0].DropCount(),
                 "DATA": topology.loss_models[1].DropCount()}
    finally:
        ns.Simulator.Destroy()

    reclaimed = sender.freed
    retained_tail = sender.retained
    teardown_released = sender.teardown()
    (output_dir / f"{case}.trace").write_text("\n".join(trace) + "\n", encoding="utf-8")
    if receiver.failure or receiver.completed_ns is None:
        raise RuntimeError(receiver.failure or "ns-3 stopped before the transfer completed")
    expected_drops = expected_device_drops(rules)
    if drops != expected_drops:
        raise RuntimeError(f"expected device drops {expected_drops}, observed {drops}")
    corrupted_sent = channel.corrupted_sent
    corrupted_ignored = sender.corrupted + receiver.corrupted
    if corrupt_rules and (corrupted_sent != len(corrupt_rules)
                          or corrupted_ignored != len(corrupt_rules)):
        raise RuntimeError(
            f"expected {len(corrupt_rules)} corrupted packets, sent {corrupted_sent}, "
            f"ignored {corrupted_ignored}"
        )
    if corrupted_ignored != corrupted_sent:
        raise RuntimeError(
            f"corrupted packet count mismatch: sent {corrupted_sent}, ignored {corrupted_ignored}"
        )
    if receiver.delivered != original:
        raise RuntimeError("the receiver's reconstructed bytes differ from the input")

    received_file = output_dir / f"{case}.received.bin"
    received_file.write_bytes(receiver.delivered)
    received_bytes = received_file.read_bytes()
    if received_bytes != original:
        raise RuntimeError("the on-disk received file differs from the input")
    return build_result(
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
        f"{case}.trace",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=("all", *CASES), default="all")
    parser.add_argument("--input", type=Path, help="input file (default: built-in binary demo)")
    parser.add_argument("--output-dir", type=Path, default=Path("results"))
    args = parser.parse_args()
    selected = CASES if args.case == "all" else (args.case,)
    output_dir = args.output_dir

    try:
        outputs = [output_dir / "summary.json"]
        for case in selected:
            outputs.extend(output_dir / f"{case}{ext}" for ext in (".received.bin", ".trace"))
        if args.input:
            source = args.input
            original = source.read_bytes()
            if any(path.resolve() == source.resolve() or (path.exists() and path.samefile(source))
                   for path in outputs):
                raise ValueError("choose an output directory that does not overwrite the input")
        else:
            source = output_dir / "original.bin"
            original = b"".join(sha256(i.to_bytes(4, "big")).digest() for i in range(367))
            outputs.append(source)

        if any(path.is_symlink() for path in outputs):
            raise ValueError("choose an output directory without symlinked result files")
        chunks = [original[i:i + CHUNK_SIZE] for i in range(0, len(original), CHUNK_SIZE)]
        ns, bridge = load_ns3()
        output_dir.mkdir(parents=True, exist_ok=True)
        if args.input is None:
            source.write_bytes(original)
        print(f"Input {source} | {len(original)} bytes | {len(chunks)} chunks", flush=True)
        results = []
        for case in selected:
            result = simulate(ns, bridge, case, original, chunks, output_dir)
            results.append(result)
            print(f"{case:<20} exact match | {result['elapsed_ms']:9.6f} ms | "
                  f"order {result['order_retries']} | timeout {result['timeout_retries']} | "
                  f"duplicates {result['duplicates_ignored']} | "
                  f"corrupted {result['corrupted_ignored']}", flush=True)
        if source.read_bytes() != original:
            raise RuntimeError("the input file changed while the simulation was running")
        (output_dir / "summary.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    except (OSError, RuntimeError, ValueError) as error:
        print(f"RDQ simulation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
