"""Run the RDQ file transfer over two ns-3 UDP endpoints."""

import argparse
from array import array
from hashlib import sha256
import json
from pathlib import Path
import sys

from core import (
    ACK_NONE,
    CHUNK_SIZE,
    DATA,
    HEADER_SIZE,
    RTO_NS,
    SNACK,
    Receiver,
    Sender,
    encode_packet,
)


CASES = (
    "no-loss",
    "data-loss",
    "retransmission-loss",
    "request-loss",
    "tail-loss",
    "duplicate-data",
    "corrupt-data",
    "corrupt-request",
)
START_MS = 1
START_NS = START_MS * 1_000_000
PORTS = (9000, 9001)

# cppyy adapts Python callables and byte buffers through these ns-3 APIs.
BINDINGS = r"""
#include <functional>
#include "ns3/core-module.h"
#include "ns3/internet-module.h"
#include "ns3/network-module.h"
#include "ns3/point-to-point-module.h"

namespace RdqDemo {
class MarkedPacketErrorModel : public ns3::ErrorModel {
public:
    static ns3::TypeId GetTypeId() {
        static ns3::TypeId tid = ns3::TypeId("RdqDemo::MarkedPacketErrorModel")
            .SetParent<ns3::ErrorModel>();
        return tid;
    }
    unsigned DropCount() const { return drops; }
private:
    bool DoCorrupt(ns3::Ptr<ns3::Packet> packet) override {
        ns3::FlowIdTag tag;
        if (!packet->PeekPacketTag(tag)) {
            return false;
        }
        ++drops;
        return true;
    }
    void DoReset() override { drops = 0; }
    unsigned drops = 0;
};

ns3::Ptr<MarkedPacketErrorModel> InstallLoss(ns3::Ptr<ns3::NetDevice> device) {
    auto model = ns3::CreateObject<MarkedPacketErrorModel>();
    ns3::DynamicCast<ns3::PointToPointNetDevice>(device)->SetReceiveErrorModel(model);
    return model;
}

bool BindAndConnect(ns3::Ptr<ns3::Socket> socket,
                    const ns3::InetSocketAddress& local,
                    const ns3::InetSocketAddress& peer) {
    return socket->Bind(local) == 0 && socket->Connect(peer) == 0;
}

int Send(ns3::Ptr<ns3::Socket> socket, const uint8_t* bytes, uint32_t size, bool drop) {
    auto packet = ns3::Create<ns3::Packet>(bytes, size);
    if (drop) {
        packet->AddPacketTag(ns3::FlowIdTag(1));
    }
    return socket->Send(packet);
}

void OnReceive(ns3::Ptr<ns3::Socket> socket, const std::function<void()>& receive) {
    socket->SetRecvCallback(ns3::Callback<void, ns3::Ptr<ns3::Socket>>(
        [receive](ns3::Ptr<ns3::Socket>) { receive(); }));
}

ns3::EventId Schedule(ns3::Time delay, const std::function<void()>& action) {
    return ns3::Simulator::Schedule(delay, [action]() { action(); });
}
}
"""


def load_ns3():
    try:
        from ns import ns
    except ModuleNotFoundError as error:
        raise RuntimeError("install the Linux ns-3 Python bindings from requirements.txt") from error
    if not ns.cppyy.cppdef(BINDINGS):
        raise RuntimeError("could not load the ns-3 socket and simulator bindings")
    return ns, ns.cppyy.gbl.RdqDemo


def scenarios(chunks):
    if chunks:
        last = len(chunks) - 1
        return {
            "no-loss": (set(), set()),
            "data-loss": ({(DATA, 0, 1)}, set()),
            "retransmission-loss": ({(DATA, 0, 1), (DATA, 0, 2)}, set()),
            "request-loss": ({(SNACK, 0, 1)}, set()),
            "tail-loss": ({(DATA, last, 1)}, set()),
            "duplicate-data": (set(), set()),
            "corrupt-data": (set(), {(DATA, 0, 1)}),
            "corrupt-request": (set(), {(SNACK, 0, 1)}),
        }
    return {case: (set(), set()) for case in CASES}


def simulate(ns, bridge, case, original, chunks, output_dir):
    trace = []
    rules, corrupt_rules = scenarios(chunks)[case]
    duplicate_seq = min(1, len(chunks) - 1) if case == "duplicate-data" else -1
    corrupted_sent = 0
    timer = None
    sender = None
    receiver = None

    def now():
        return ns.Simulator.Now().GetNanoSeconds()

    def state_snapshot():
        if sender is None or receiver is None:
            return {
                "una": None,
                "nxt": 0,
                "ack": None,
                "end": None,
                "eaq": [],
                "rto_ms": RTO_NS / 1_000_000,
                "srtt_ms": None,
                "freed": 0,
            }
        eaq = [
            {
                "seq": request.SEQ,
                "ts_ms": round((request.TS - START_NS) / 1_000_000, 6),
                "rtx": request.RTX,
                "ooo": request.OOO,
            }
            for request in receiver.eaq.values()
        ]
        return {
            "una": receiver.RCV_UNA,
            "nxt": receiver.RCV_NXT,
            "ack": receiver.RCV_ACK,
            "end": receiver.RCV_END,
            "eaq": eaq,
            "rto_ms": round(receiver.rto_ns / 1_000_000, 6),
            "srtt_ms": (
                None
                if receiver.srtt_ns is None
                else round(receiver.srtt_ns / 1_000_000, 6)
            ),
            "freed": sender.freed,
        }

    def log(message):
        snapshot = state_snapshot()
        state = json.dumps(snapshot, separators=(",", ":"), ensure_ascii=True)
        trace.append(
            f"{(now() - START_NS) / 1e6:10.6f} ms  {message} | state={state}"
        )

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

    def send(socket, kind, seq, attempt, payload=b"", timestamp=0,
             cumulative_ack=ACK_NONE):
        nonlocal corrupted_sent
        datagram = array(
            "B",
            encode_packet(
                kind,
                seq,
                attempt,
                payload,
                timestamp=timestamp,
                cumulative_ack=cumulative_ack,
            ),
        )
        drop = (kind, seq, attempt) in rules
        corrupt = (kind, seq, attempt) in corrupt_rules
        name = "SNACK" if kind == SNACK else "DATA"
        if corrupt:
            # Flip one bit so the packet fails the receiver's CRC32 check.
            datagram[-1] ^= 0x01
            corrupted_sent += 1
        fault = " [drop at peer device]" if drop else ""
        if corrupt:
            fault += " [corrupt bit]"
        log(f"send {name} seq={seq} attempt={attempt}{fault}")
        if bridge.Send(socket, datagram, len(datagram), drop) != len(datagram):
            raise RuntimeError(f"ns-3 UDP send failed for {name} {seq}/{attempt}")
        if kind == DATA and seq == duplicate_seq and attempt == 1:
            log(f"send extra DATA seq={seq} attempt={attempt}")
            if bridge.Send(socket, datagram, len(datagram), False) != len(datagram):
                raise RuntimeError("ns-3 UDP send failed for duplicate DATA")

    def drain(socket, endpoint):
        while packet := socket.Recv():
            data = array("B", [0]) * packet.GetSize()
            packet.CopyData(data, len(data))
            endpoint.receive(data.tobytes())

    try:
        nodes = ns.NodeContainer()
        nodes.Create(2)
        link = ns.PointToPointHelper()
        link.SetDeviceAttribute("DataRate", ns.StringValue("5Mbps"))
        link.SetChannelAttribute("Delay", ns.StringValue("2ms"))
        devices = link.Install(nodes)
        loss_models = [bridge.InstallLoss(devices.Get(i)) for i in range(2)]
        ns.InternetStackHelper().Install(nodes)
        addresses = ns.Ipv4AddressHelper()
        addresses.SetBase(ns.Ipv4Address("10.1.1.0"), ns.Ipv4Mask("255.255.255.0"))
        interfaces = addresses.Assign(devices)
        socket_type = ns.TypeId.LookupByName("ns3::UdpSocketFactory")
        sockets = [ns.Socket.CreateSocket(nodes.Get(i), socket_type) for i in range(2)]
        endpoints = [ns.InetSocketAddress(interfaces.GetAddress(i), PORTS[i]) for i in range(2)]
        for i, socket in enumerate(sockets):
            if not bridge.BindAndConnect(socket, endpoints[i], endpoints[1 - i]):
                raise RuntimeError(f"could not bind or connect UDP socket on node {i}")

        def sender_wire_send(kind, seq, attempt, payload=b"", timestamp=0,
                             cumulative_ack=ACK_NONE):
            send(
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
            send(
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
            lambda *args: send(sockets[0], *args),
            log,
            wire_send=sender_wire_send,
        )
        receiver = Receiver(
            len(original),
            lambda *args: send(sockets[1], *args),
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
        drops = {"SNACK": loss_models[0].DropCount(), "DATA": loss_models[1].DropCount()}
    finally:
        ns.Simulator.Destroy()

    reclaimed = sender.freed
    retained_tail = sender.retained
    teardown_released = sender.teardown()
    (output_dir / f"{case}.trace").write_text("\n".join(trace) + "\n", encoding="utf-8")
    if receiver.failure or receiver.completed_ns is None:
        raise RuntimeError(receiver.failure or "ns-3 stopped before the transfer completed")
    expected_drops = {
        "SNACK": sum(kind == SNACK for kind, _, _ in rules),
        "DATA": sum(kind == DATA for kind, _, _ in rules),
    }
    if drops != expected_drops:
        raise RuntimeError(f"expected device drops {expected_drops}, observed {drops}")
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
    return {
        "case": case,
        "bytes": len(received_bytes),
        "chunks": len(chunks),
        "device_drops": drops,
        "order_retries": receiver.order_retries,
        "timeout_retries": receiver.timeout_retries,
        "retries": receiver.order_retries + receiver.timeout_retries,
        "duplicates_ignored": receiver.duplicates,
        "corrupted_sent": corrupted_sent,
        "corrupted_ignored": corrupted_ignored,
        "elapsed_ms": (receiver.completed_ns - receiver.started_ns) / 1e6,
        "byte_equal": True,
        "sha256": sha256(received_bytes).hexdigest(),
        "sender_reclaimed": reclaimed,
        "sender_retained_tail": retained_tail,
        "sender_teardown_released": teardown_released,
        "rto_ms": round(receiver.rto_ns / 1_000_000, 6),
        "srtt_ms": (
            None
            if receiver.srtt_ns is None
            else round(receiver.srtt_ns / 1_000_000, 6)
        ),
        "header_bytes": HEADER_SIZE,
        "received_file": received_file.name,
        "trace_file": f"{case}.trace",
    }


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
