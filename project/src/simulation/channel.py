"""ns-3 bridge bindings, fault injection, and socket draining."""

from array import array

from rdq import ACK_NONE, DATA, SNACK, encode_packet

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


class FaultChannel:
    """Encode packets and apply scripted drop, corruption, and duplicate faults."""

    def __init__(self, bridge, rules, corrupt_rules, duplicate_seq, log):
        self.bridge = bridge
        self.rules = rules
        self.corrupt_rules = corrupt_rules
        self.duplicate_seq = duplicate_seq
        self.log = log
        self.corrupted_sent = 0

    def send(self, socket, kind, seq, attempt, payload=b"", timestamp=0,
             cumulative_ack=ACK_NONE):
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
        drop = (kind, seq, attempt) in self.rules
        corrupt = (kind, seq, attempt) in self.corrupt_rules
        name = "SNACK" if kind == SNACK else "DATA"
        if corrupt:
            # Flip one bit so the packet fails the receiver's CRC32 check.
            datagram[-1] ^= 0x01
            self.corrupted_sent += 1
        fault = " [drop at peer device]" if drop else ""
        if corrupt:
            fault += " [corrupt bit]"
        self.log(f"send {name} seq={seq} attempt={attempt}{fault}")
        if self.bridge.Send(socket, datagram, len(datagram), drop) != len(datagram):
            raise RuntimeError(f"ns-3 UDP send failed for {name} {seq}/{attempt}")
        if kind == DATA and seq == self.duplicate_seq and attempt == 1:
            self.log(f"send extra DATA seq={seq} attempt={attempt}")
            if self.bridge.Send(socket, datagram, len(datagram), False) != len(datagram):
                raise RuntimeError("ns-3 UDP send failed for duplicate DATA")


def drain(socket, endpoint):
    while packet := socket.Recv():
        data = array("B", [0]) * packet.GetSize()
        packet.CopyData(data, len(data))
        endpoint.receive(data.tobytes())
