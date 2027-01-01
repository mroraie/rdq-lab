/*
 * Real ns-3 TCP NewReno comparison for paper Sections 6.2, 6.3 and 6.4.
 *
 * Differences from a stock ns-3 TCP run are limited to the paper's stated
 * emulation choices: a fixed congestion window (constant across fast
 * retransmit / timeout), Limited Transmit and delayed ACK disabled, a large
 * MTU, and an error model that only drops forward TCP DATA packets.  SACK is
 * the only toggle between the two protocols.
 *
 * Build (outside the repository, no binary is stored in the workspace):
 *   NS3=$PWD/.venv/lib/python3.12/site-packages/ns3
 *   g++ -O2 -std=c++20 -I$NS3/include paper/bonus/tcp/tcp_sim.cc \
 *       -L$NS3/lib64 -Wl,-rpath,$NS3/lib64 -Wl,--no-as-needed \
 *       -lns3.44-internet -lns3.44-point-to-point -lns3.44-network \
 *       -lns3.44-applications -lns3.44-core -lpthread \
 *       -o /tmp/tcp-sim-build/tcp_sim
 */

#include "ns3/core-module.h"
#include "ns3/network-module.h"
#include "ns3/internet-module.h"
#include "ns3/point-to-point-module.h"
#include "ns3/error-model.h"
#include "ns3/tcp-socket-base.h"
#include "ns3/tcp-congestion-ops.h"
#include "ns3/tcp-recovery-ops.h"
#include "ns3/tcp-header.h"
#include "ns3/tcp-socket-factory.h"
#include "ns3/inet-socket-address.h"
#include "ns3/ipv4-address.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

using namespace ns3;

// ---------------------------------------------------------------------------
// Run-wide state (one simulation per process)
// ---------------------------------------------------------------------------

struct Stats
{
    std::string section;
    std::string protocol;
    std::string scenario;
    double ber = 0.0;
    uint32_t seed = 1;

    uint64_t targetFileBytes = 0; // 0 for the infinite stream scenario
    bool hasFileTarget = false;
    bool completed = false;
    Time completionTime = Seconds(0);

    uint64_t deliveredBytes = 0;   // unique bytes returned to the application
    uint64_t duplicateBytes = 0;   // duplicate TCP DATA bytes arriving at IP
    uint64_t rxDataBytes = 0;      // all successfully received TCP DATA bytes
    uint64_t rxUniqueBytes = 0;    // unique TCP DATA bytes at IP

    uint64_t rtoCount = 0;
    uint64_t actualLosses = 0;
    uint64_t originalLosses = 0;
    uint64_t retransLosses = 0;
    uint64_t retransmissions = 0;
    uint64_t dataSegmentsTx = 0;

    // Section 6.2 targeted deterministic drop instrumentation.
    bool targetSet = false;
    uint32_t targetSeq = 0;
    uint32_t targetDrops = 0;
    Time lastDropTime = Seconds(0);
    bool recoverySet = false;
    double recoveryMs = -1.0;
};

static Stats g_stats;
static double g_simLimit = 60.0;
static double g_drain = 0.05;
static uint32_t g_windowSegments = 4;
static uint32_t g_mss = 2048;
static std::vector<Ptr<TcpSocketState>> g_tcbs;
static bool g_stopped = false;

static void StopRunNow()
{
    if (!g_stopped)
    {
        g_stopped = true;
        Simulator::Stop();
    }
}

// ---------------------------------------------------------------------------
// Packet parsing helpers (PPP -> IPv4 -> TCP, no fragmentation in this setup)
// ---------------------------------------------------------------------------

struct TcpInfo
{
    uint16_t srcPort = 0;
    uint16_t dstPort = 0;
    uint32_t seq = 0;
    uint32_t ack = 0;
    uint32_t payloadLen = 0;
    uint8_t flags = 0;
};

static uint16_t ReadBE16(const uint8_t* p)
{
    return static_cast<uint16_t>((static_cast<uint16_t>(p[0]) << 8) | p[1]);
}

static uint32_t ReadBE32(const uint8_t* p)
{
    return (static_cast<uint32_t>(p[0]) << 24) | (static_cast<uint32_t>(p[1]) << 16) |
           (static_cast<uint32_t>(p[2]) << 8) | static_cast<uint32_t>(p[3]);
}

// The receive error model sees a PPP header (2 bytes) prepended to IPv4.
static bool ParseTcpPacket(Ptr<const Packet> packet, TcpInfo& out)
{
    uint32_t size = packet->GetSize();
    if (size < 40)
    {
        return false;
    }
    std::vector<uint8_t> buf(size);
    packet->CopyData(buf.data(), size);

    uint32_t off = 0;
    if ((buf[0] >> 4) != 4)
    {
        off = 2; // skip PPP protocol field
    }
    if (off + 20 > size || (buf[off] >> 4) != 4)
    {
        return false;
    }
    uint32_t ihl = static_cast<uint32_t>(buf[off] & 0x0f) * 4;
    if (ihl < 20 || off + ihl + 20 > size || buf[off + 9] != 6)
    {
        return false;
    }
    uint32_t totalLen = ReadBE16(&buf[off + 2]);
    uint32_t ipEnd = (totalLen == 0) ? size : std::min<uint32_t>(size, off + totalLen);
    if (ipEnd < off + ihl + 20)
    {
        return false;
    }
    uint32_t tcp = off + ihl;
    uint32_t doff = static_cast<uint32_t>(buf[tcp + 12] >> 4) * 4;
    if (doff < 20 || tcp + doff > ipEnd)
    {
        return false;
    }
    out.srcPort = ReadBE16(&buf[tcp]);
    out.dstPort = ReadBE16(&buf[tcp + 2]);
    out.seq = ReadBE32(&buf[tcp + 4]);
    out.ack = ReadBE32(&buf[tcp + 8]);
    out.flags = buf[tcp + 13];
    out.payloadLen = ipEnd - (tcp + doff);
    return true;
}

static uint32_t StreamKey(const TcpInfo& info)
{
    return (static_cast<uint32_t>(info.srcPort) << 16) | info.dstPort;
}

// Tracks the union of TCP sequence ranges seen for each stream and returns
// how many bytes of an arriving segment were not seen before.
class IntervalTracker
{
  public:
    struct Stream
    {
        bool hasBase = false;
        uint32_t baseSeq = 0;
        std::map<uint64_t, uint64_t> intervals; // start -> end, non-overlapping
        uint64_t uniqueBytes = 0;
    };

    void ObserveSyn(uint32_t key, uint32_t synSeq)
    {
        Stream& s = m_streams[key];
        if (!s.hasBase)
        {
            s.hasBase = true;
            s.baseSeq = synSeq + 1;
        }
    }

    uint64_t Add(uint32_t key, uint32_t seq, uint32_t len)
    {
        if (len == 0)
        {
            return 0;
        }
        Stream& s = m_streams[key];
        if (!s.hasBase)
        {
            s.hasBase = true;
            s.baseSeq = seq;
        }
        uint64_t start = static_cast<uint32_t>(seq - s.baseSeq);
        uint64_t end = start + len;

        uint64_t before = s.uniqueBytes;
        auto it = s.intervals.lower_bound(start);
        if (it != s.intervals.begin())
        {
            auto prev = std::prev(it);
            if (prev->second >= start)
            {
                it = prev;
            }
        }
        uint64_t ns = start;
        uint64_t ne = end;
        while (it != s.intervals.end() && it->first <= ne)
        {
            if (it->second < ns)
            {
                ++it;
                continue;
            }
            ns = std::min(ns, it->first);
            ne = std::max(ne, it->second);
            it = s.intervals.erase(it);
        }
        uint64_t oldCovered = 0;
        // The bytes in [start,end) already present are accounted by the
        // difference between the merged interval size and the new interval.
        // Recompute exact added bytes by overlapping with the removed ranges:
        // (simpler and safe for full-segment retransmissions)
        (void)oldCovered;
        s.intervals[ns] = ne;
        s.uniqueBytes = 0;
        for (const auto& kv : s.intervals)
        {
            s.uniqueBytes += kv.second - kv.first;
        }
        return s.uniqueBytes - before;
    }

  private:
    std::map<uint32_t, Stream> m_streams;
};

static IntervalTracker g_attemptTracker; // every DATA arrival attempt at receiver
static IntervalTracker g_rxTracker;      // DATA segments that survived the error model

// ---------------------------------------------------------------------------
// Fixed-window NewReno congestion control and recovery for ns-3 TCP
// ---------------------------------------------------------------------------

class FixedWindowCongestionOps : public TcpCongestionOps
{
  public:
    static TypeId GetTypeId()
    {
        static TypeId tid =
            TypeId("ns3::FixedWindowCongestionOps")
                .SetParent<TcpCongestionOps>()
                .SetGroupName("Internet")
                .AddConstructor<FixedWindowCongestionOps>()
                .AddAttribute("WindowSegments",
                              "Fixed congestion window in segments",
                              UintegerValue(4),
                              MakeUintegerAccessor(&FixedWindowCongestionOps::m_windowSegments),
                              MakeUintegerChecker<uint32_t>());
        return tid;
    }

    FixedWindowCongestionOps()
        : TcpCongestionOps()
    {
    }

    FixedWindowCongestionOps(const FixedWindowCongestionOps& other)
        : TcpCongestionOps(other),
          m_windowSegments(other.m_windowSegments)
    {
    }

    std::string GetName() const override
    {
        return "FixedWindowNewReno";
    }

    void Init(Ptr<TcpSocketState> tcb) override
    {
        // Keep the TCB reachable for the post-RTO cwnd restoration hook.
        if (std::find(g_tcbs.begin(), g_tcbs.end(), tcb) == g_tcbs.end())
        {
            g_tcbs.push_back(tcb);
        }
    }

    uint32_t GetSsThresh(Ptr<const TcpSocketState> tcb, uint32_t /*bytesInFlight*/) override
    {
        return m_windowSegments * tcb->m_segmentSize;
    }

    void IncreaseWindow(Ptr<TcpSocketState> tcb, uint32_t /*segmentsAcked*/) override
    {
        // The paper's fixed-window experiment does not grow or shrink cwnd.
        tcb->m_cWnd = m_windowSegments * tcb->m_segmentSize;
        tcb->m_cWndInfl = tcb->m_cWnd;
    }

    void CongestionStateSet(Ptr<TcpSocketState> tcb,
                            const TcpSocketState::TcpCongState_t newState) override
    {
        // ns-3 calls CongestionStateSet(CA_LOSS) from ReTxTimeout only.
        if (newState == TcpSocketState::CA_LOSS)
        {
            ++g_stats.rtoCount;
        }
        if (tcb)
        {
            tcb->m_cWnd = m_windowSegments * tcb->m_segmentSize;
        }
    }

    Ptr<TcpCongestionOps> Fork() override
    {
        return CopyObject<FixedWindowCongestionOps>(this);
    }

  private:
    uint32_t m_windowSegments = 4;
};

NS_OBJECT_ENSURE_REGISTERED(FixedWindowCongestionOps);

class FixedWindowRecovery : public TcpRecoveryOps
{
  public:
    static TypeId GetTypeId()
    {
        static TypeId tid = TypeId("ns3::FixedWindowRecovery")
                                .SetParent<TcpRecoveryOps>()
                                .SetGroupName("Internet")
                                .AddConstructor<FixedWindowRecovery>();
        return tid;
    }

    FixedWindowRecovery()
        : TcpRecoveryOps()
    {
    }

    FixedWindowRecovery(const FixedWindowRecovery& other)
        : TcpRecoveryOps(other)
    {
    }

    std::string GetName() const override
    {
        return "FixedWindowRecovery";
    }

    void EnterRecovery(Ptr<TcpSocketState> tcb,
                       uint32_t /*dupAckCount*/,
                       uint32_t /*unAckDataCount*/,
                       uint32_t /*deliveredBytes*/) override
    {
        tcb->m_cWnd = tcb->m_ssThresh;
        tcb->m_cWndInfl = tcb->m_ssThresh;
    }

    void DoRecovery(Ptr<TcpSocketState> tcb,
                    uint32_t /*deliveredBytes*/,
                    bool /*isDupAck*/) override
    {
        // NewReno retransmission logic lives in TcpSocketBase; keep the
        // recovery window fixed as in the paper.
        tcb->m_cWnd = tcb->m_ssThresh;
        tcb->m_cWndInfl = tcb->m_ssThresh;
    }

    void ExitRecovery(Ptr<TcpSocketState> tcb) override
    {
        tcb->m_cWnd = tcb->m_ssThresh;
        tcb->m_cWndInfl = tcb->m_ssThresh;
    }

    Ptr<TcpRecoveryOps> Fork() override
    {
        return CopyObject<FixedWindowRecovery>(this);
    }
};

NS_OBJECT_ENSURE_REGISTERED(FixedWindowRecovery);

static void RestoreAllFixedCwnd()
{
    for (const auto& tcb : g_tcbs)
    {
        if (tcb)
        {
            tcb->m_cWnd = g_windowSegments * tcb->m_segmentSize;
            tcb->m_cWndInfl = tcb->m_cWnd;
        }
    }
}

// ---------------------------------------------------------------------------
// Forward-TCP-DATA-only error model
// ---------------------------------------------------------------------------

class DataOnlyErrorModel : public ErrorModel
{
  public:
    static TypeId GetTypeId()
    {
        static TypeId tid = TypeId("ns3::DataOnlyErrorModel")
                                .SetParent<ErrorModel>()
                                .SetGroupName("Internet")
                                .AddConstructor<DataOnlyErrorModel>();
        return tid;
    }

    DataOnlyErrorModel()
        : ErrorModel(),
          m_rv(CreateObject<UniformRandomVariable>())
    {
    }

    void SetBer(double ber)
    {
        m_ber = ber;
    }

    void SetDeterministicDrops(uint32_t drops)
    {
        m_deterministicDrops = drops;
    }

    void SetStream(int64_t stream)
    {
        m_rv->SetStream(stream);
    }

  private:
    bool DoCorrupt(Ptr<Packet> packet) override
    {
        TcpInfo info;
        if (!ParseTcpPacket(packet, info))
        {
            return false;
        }

        // Handshake and pure ACK segments are never corrupted.  Forward DATA
        // is the only traffic this receiver-side error model acts on.
        if ((info.flags & 0x02) != 0) // SYN
        {
            g_attemptTracker.ObserveSyn(StreamKey(info), info.seq);
            return false;
        }
        if (info.payloadLen == 0)
        {
            return false;
        }

        uint64_t added = g_attemptTracker.Add(StreamKey(info), info.seq, info.payloadLen);
        bool drop = false;

        if (m_deterministicDrops > 0)
        {
            if (!g_stats.targetSet)
            {
                g_stats.targetSet = true;
                g_stats.targetSeq = info.seq;
            }
            if (info.seq == g_stats.targetSeq && g_stats.targetDrops < m_deterministicDrops)
            {
                drop = true;
            }
        }
        else if (m_ber > 0.0)
        {
            // Same bit-error semantics as ns-3 RateErrorModel ERROR_UNIT_BIT,
            // applied only to forward DATA packets.
            double p = 1.0 - std::pow(1.0 - m_ber, 8.0 * static_cast<double>(packet->GetSize()));
            drop = (m_rv->GetValue() < p);
        }

        if (drop)
        {
            ++g_stats.actualLosses;
            if (added > 0)
            {
                ++g_stats.originalLosses;
            }
            else
            {
                ++g_stats.retransLosses;
            }
            if (m_deterministicDrops > 0)
            {
                ++g_stats.targetDrops;
                g_stats.lastDropTime = Simulator::Now();
            }
        }
        return drop;
    }

    void DoReset() override
    {
    }

    double m_ber = 0.0;
    uint32_t m_deterministicDrops = 0;
    Ptr<UniformRandomVariable> m_rv;
};

NS_OBJECT_ENSURE_REGISTERED(DataOnlyErrorModel);

// ---------------------------------------------------------------------------
// Receiver-side IP-layer trace: duplicate TCP DATA arrivals
// ---------------------------------------------------------------------------

static void OnMacRx(Ptr<const Packet> packet)
{
    TcpInfo info;
    if (!ParseTcpPacket(packet, info))
    {
        return;
    }
    uint32_t key = StreamKey(info);
    if ((info.flags & 0x02) != 0) // SYN
    {
        g_rxTracker.ObserveSyn(key, info.seq);
        return;
    }
    if (info.payloadLen == 0)
    {
        return;
    }
    uint64_t added = g_rxTracker.Add(key, info.seq, info.payloadLen);
    g_stats.rxDataBytes += info.payloadLen;
    g_stats.rxUniqueBytes += added;
    g_stats.duplicateBytes += info.payloadLen - added;

    // Section 6.2 recovery delay: time from the targeted drop arrival to the
    // first successful arrival of that sequence range.
    if (g_stats.targetSet && g_stats.targetDrops > 0 && !g_stats.recoverySet &&
        info.seq == g_stats.targetSeq)
    {
        g_stats.recoveryMs =
            (Simulator::Now().GetSeconds() - g_stats.lastDropTime.GetSeconds()) * 1000.0;
        g_stats.recoverySet = true;
    }
}

// ---------------------------------------------------------------------------
// Applications
// ---------------------------------------------------------------------------

class BenchReceiver : public Application
{
  public:
    static TypeId GetTypeId()
    {
        static TypeId tid = TypeId("ns3::BenchReceiver")
                                .SetParent<Application>()
                                .SetGroupName("Bench")
                                .AddConstructor<BenchReceiver>();
        return tid;
    }

    void SetPort(uint16_t port)
    {
        m_port = port;
    }

  private:
    void StartApplication() override
    {
        m_socket = Socket::CreateSocket(GetNode(), TcpSocketFactory::GetTypeId());
        m_socket->SetAttribute("RcvBufSize", UintegerValue(8 * 1024 * 1024));
        m_socket->SetAttribute("SegmentSize", UintegerValue(g_mss));
        m_socket->SetAttribute("DelAckCount", UintegerValue(1));
        m_socket->SetAcceptCallback(MakeNullCallback<bool, Ptr<Socket>, const Address&>(),
                                    MakeCallback(&BenchReceiver::HandleAccept, this));
        m_socket->Bind(InetSocketAddress(Ipv4Address::GetAny(), m_port));
        m_socket->Listen();
    }

    void HandleAccept(Ptr<Socket> socket, const Address& /*from*/)
    {
        socket->SetRecvCallback(MakeCallback(&BenchReceiver::HandleRead, this));
    }

    void HandleRead(Ptr<Socket> socket)
    {
        while (true)
        {
            Ptr<Packet> p = socket->Recv();
            if (!p)
            {
                break;
            }
            uint32_t n = p->GetSize();
            if (n == 0)
            {
                break;
            }
            g_stats.deliveredBytes += n;
            MaybeComplete();
        }
    }

    void MaybeComplete()
    {
        if (!g_stats.hasFileTarget || g_stats.completed)
        {
            return;
        }
        if (g_stats.deliveredBytes >= g_stats.targetFileBytes)
        {
            g_stats.completed = true;
            g_stats.completionTime = Simulator::Now();
            double stopAt = std::min(g_stats.completionTime.GetSeconds() + g_drain, g_simLimit);
            double delay = std::max(0.0, stopAt - Simulator::Now().GetSeconds());
            Simulator::Schedule(Seconds(delay), &StopRunNow);
        }
    }

    Ptr<Socket> m_socket;
    uint16_t m_port = 9000;
};

NS_OBJECT_ENSURE_REGISTERED(BenchReceiver);

class BenchSender : public Application
{
  public:
    static TypeId GetTypeId()
    {
        static TypeId tid = TypeId("ns3::BenchSender")
                                .SetParent<Application>()
                                .SetGroupName("Bench")
                                .AddConstructor<BenchSender>();
        return tid;
    }

    void SetRemote(const Address& peer, uint16_t port)
    {
        m_peer = InetSocketAddress(Ipv4Address::ConvertFrom(peer), port);
    }

    void SetMaxBytes(uint64_t maxBytes)
    {
        m_maxBytes = maxBytes; // 0 means unbounded
    }

    void SetSendSize(uint32_t size)
    {
        m_sendSize = size;
    }

  private:
    void StartApplication() override
    {
        m_socket = Socket::CreateSocket(GetNode(), TcpSocketFactory::GetTypeId());
        m_socket->SetAttribute("SndBufSize", UintegerValue(8 * 1024 * 1024));
        m_socket->SetAttribute("SegmentSize", UintegerValue(g_mss));
        m_socket->SetAttribute("InitialCwnd", UintegerValue(g_windowSegments));
        m_socket->SetAttribute("DelAckCount", UintegerValue(1));

        Ptr<TcpSocketBase> tcp = DynamicCast<TcpSocketBase>(m_socket);
        if (tcp)
        {
            tcp->TraceConnectWithoutContext("Retransmission",
                                            MakeCallback(&BenchSender::OnRetransmission, this));
            tcp->TraceConnectWithoutContext("Tx", MakeCallback(&BenchSender::OnTx, this));
        }
        m_socket->SetConnectCallback(MakeCallback(&BenchSender::ConnectionSucceeded, this),
                                     MakeCallback(&BenchSender::ConnectionFailed, this));
        m_socket->SetSendCallback(MakeCallback(&BenchSender::HandleSend, this));
        m_socket->Connect(m_peer);
    }

    void ConnectionSucceeded(Ptr<Socket> /*socket*/)
    {
        m_connected = true;
        SendData();
    }

    void ConnectionFailed(Ptr<Socket> /*socket*/)
    {
        m_connected = false;
    }

    void HandleSend(Ptr<Socket> /*socket*/, uint32_t /*available*/)
    {
        SendData();
    }

    void SendData()
    {
        if (!m_connected || !m_socket)
        {
            return;
        }
        while (m_maxBytes == 0 || m_bytesSent < m_maxBytes)
        {
            uint32_t toSend = m_sendSize;
            if (m_maxBytes > 0)
            {
                uint64_t remaining = m_maxBytes - m_bytesSent;
                if (remaining < toSend)
                {
                    toSend = static_cast<uint32_t>(remaining);
                }
            }
            Ptr<Packet> p = Create<Packet>(toSend);
            int actual = m_socket->Send(p);
            if (actual <= 0)
            {
                break;
            }
            m_bytesSent += static_cast<uint64_t>(actual);
        }
    }

    void OnTx(Ptr<const Packet> p, const TcpHeader& /*header*/, Ptr<const TcpSocketBase> /*sock*/)
    {
        if (p->GetSize() > 0)
        {
            ++g_stats.dataSegmentsTx;
        }
    }

    void OnRetransmission(Ptr<const Packet> p,
                          const TcpHeader& /*header*/,
                          const Address& /*local*/,
                          const Address& /*peer*/,
                          Ptr<const TcpSocketBase> /*sock*/)
    {
        if (p->GetSize() > 0)
        {
            ++g_stats.retransmissions;
        }
        // A retransmission timeout makes stock ns-3 reset cwnd to 1 MSS
        // immediately before this trace fires, and ReTxTimeout asserts that
        // at most one segment is in flight when it returns.  Defer the
        // paper's fixed-window restore to a zero-delay event so that stock
        // invariant is preserved; WakeSending then refills the fixed window.
        Simulator::ScheduleNow(&BenchSender::RestoreAndWake, this);
    }

    void RestoreAndWake()
    {
        RestoreAllFixedCwnd();
        WakeSending();
    }

    void WakeSending()
    {
        if (!m_connected || !m_socket)
        {
            return;
        }
        SendData();
        // TcpTxBuffer::Add accepts a zero-length packet, and TcpSocketBase::Send
        // then schedules SendPendingData if the fixed window has room.  No
        // application bytes are added.
        m_socket->Send(Create<Packet>(0));
    }

    Ptr<Socket> m_socket;
    Address m_peer;
    uint64_t m_maxBytes = 0;
    uint64_t m_bytesSent = 0;
    uint32_t m_sendSize = 1500;
    bool m_connected = false;
};

NS_OBJECT_ENSURE_REGISTERED(BenchSender);

// ---------------------------------------------------------------------------
// Command-line and simulation driver
// ---------------------------------------------------------------------------

struct Options
{
    std::string section = "6.2";
    std::string protocol = "TCP";
    std::string scenario = "no-loss";
    double ber = 0.0;
    uint32_t seed = 1;
};

static Options ParseOptions(int argc, char** argv)
{
    Options o;
    for (int i = 1; i < argc; ++i)
    {
        std::string arg(argv[i]);
        if (arg.rfind("--", 0) != 0)
        {
            continue;
        }
        size_t eq = arg.find('=');
        std::string key = arg.substr(2, eq == std::string::npos ? std::string::npos : eq - 2);
        std::string val = (eq == std::string::npos) ? "" : arg.substr(eq + 1);
        if (key == "section")
        {
            o.section = val;
        }
        else if (key == "protocol")
        {
            o.protocol = val;
        }
        else if (key == "scenario")
        {
            o.scenario = val;
        }
        else if (key == "ber")
        {
            o.ber = std::stod(val);
        }
        else if (key == "seed")
        {
            o.seed = static_cast<uint32_t>(std::stoul(val));
        }
    }
    return o;
}

static void PrintRow(Time finalTime)
{
    double elapsed;
    if (g_stats.hasFileTarget && g_stats.completed)
    {
        elapsed = g_stats.completionTime.GetSeconds();
    }
    else
    {
        elapsed = finalTime.GetSeconds();
    }

    double goodput = (elapsed > 0.0)
                         ? (static_cast<double>(g_stats.deliveredBytes) * 8.0 / elapsed / 1e6)
                         : 0.0;

    double efficiency = -1.0;
    if (g_stats.deliveredBytes + g_stats.duplicateBytes > 0)
    {
        efficiency = 100.0 * static_cast<double>(g_stats.deliveredBytes) /
                     static_cast<double>(g_stats.deliveredBytes + g_stats.duplicateBytes);
    }

    auto blankIfNeg = [](double v, int precision) -> std::string {
        if (v < 0.0)
        {
            return "";
        }
        std::ostringstream os;
        os << std::fixed << std::setprecision(precision) << v;
        return os.str();
    };

    std::ostringstream ber;
    if (g_stats.section == "6.2")
    {
        ber << "";
    }
    else
    {
        ber << std::scientific << std::setprecision(0) << g_stats.ber;
    }

    std::string completed = "";
    if (g_stats.section != "6.3")
    {
        completed = g_stats.completed ? "1" : "0";
    }

    std::string recovery = "";
    if (g_stats.section == "6.2")
    {
        if (g_stats.scenario == "no-loss")
        {
            recovery = "0.00";
        }
        else if (g_stats.recoverySet)
        {
            recovery = blankIfNeg(g_stats.recoveryMs, 2);
        }
    }

    std::cout << g_stats.section << "," << g_stats.protocol << "," << g_stats.scenario << ","
              << ber.str() << "," << g_stats.seed << "," << std::fixed << std::setprecision(6)
              << elapsed << "," << completed << "," << g_stats.deliveredBytes << ","
              << g_stats.duplicateBytes << "," << g_stats.rtoCount << "," << recovery << ","
              << std::fixed << std::setprecision(6) << goodput << ","
              << blankIfNeg(efficiency, 4) << "," << g_stats.actualLosses << ","
              << g_stats.originalLosses << "," << g_stats.retransLosses << ","
              << g_stats.retransmissions << "," << g_stats.dataSegmentsTx << "\n";
}

int main(int argc, char** argv)
{
    Options opt = ParseOptions(argc, argv);
    g_stats = Stats();
    g_stats.section = opt.section;
    g_stats.protocol = opt.protocol;
    g_stats.scenario = opt.scenario;
    g_stats.ber = opt.ber;
    g_stats.seed = opt.seed;

    bool sack = (opt.protocol == "SACK");
    if (!sack && opt.protocol != "TCP")
    {
        std::cerr << "protocol must be TCP or SACK\n";
        return 2;
    }

    uint32_t deterministicDrops = 0;
    if (opt.section == "6.2")
    {
        g_mss = 2048;
        g_windowSegments = 4;
        g_simLimit = 60.0;
        if (opt.scenario == "no-loss")
        {
            deterministicDrops = 0;
        }
        else if (opt.scenario == "data-loss")
        {
            deterministicDrops = 1;
        }
        else if (opt.scenario == "retransmission-loss")
        {
            deterministicDrops = 2;
        }
        else
        {
            std::cerr << "unknown 6.2 scenario\n";
            return 2;
        }
        g_stats.hasFileTarget = true;
        g_stats.targetFileBytes = 122880;
    }
    else if (opt.section == "6.3")
    {
        g_mss = 1500;
        g_windowSegments = 40;
        g_simLimit = 60.0;
        g_stats.scenario = "stream";
        g_stats.hasFileTarget = false;
        g_stats.targetFileBytes = 0;
    }
    else if (opt.section == "6.4")
    {
        g_mss = 1500;
        g_windowSegments = 40;
        g_simLimit = 60.0;
        g_stats.scenario = "file";
        g_stats.hasFileTarget = true;
        g_stats.targetFileBytes = 4000ULL * 1500ULL;
    }
    else
    {
        std::cerr << "section must be 6.2, 6.3 or 6.4\n";
        return 2;
    }

    RngSeedManager::SetSeed(opt.seed);
    RngSeedManager::SetRun(1);

    // TCP knobs from the paper's evaluation scope:
    //  - NewReno loss recovery, SACK only when requested
    //  - fixed congestion window (custom CC and recovery object)
    //  - delayed ACK disabled (DelAckCount=1)
    //  - Limited Transmit disabled
    //  - Timestamp option kept on so the base TCP header is 32 B, matching
    //    the paper's fixed 32 B header statement; window scaling is off.
    Config::SetDefault("ns3::TcpL4Protocol::SocketType",
                       TypeIdValue(FixedWindowCongestionOps::GetTypeId()));
    Config::SetDefault("ns3::TcpL4Protocol::RecoveryType",
                       TypeIdValue(FixedWindowRecovery::GetTypeId()));
    Config::SetDefault("ns3::FixedWindowCongestionOps::WindowSegments",
                       UintegerValue(g_windowSegments));
    Config::SetDefault("ns3::TcpSocketBase::Sack", BooleanValue(sack));
    Config::SetDefault("ns3::TcpSocketBase::Timestamp", BooleanValue(true));
    Config::SetDefault("ns3::TcpSocketBase::WindowScaling", BooleanValue(false));
    Config::SetDefault("ns3::TcpSocketBase::LimitedTransmit", BooleanValue(false));
    Config::SetDefault("ns3::TcpSocketBase::MinRto", TimeValue(Seconds(1.0)));
    Config::SetDefault("ns3::TcpSocketBase::ClockGranularity", TimeValue(MilliSeconds(1)));
    Config::SetDefault("ns3::TcpSocket::SegmentSize", UintegerValue(g_mss));
    Config::SetDefault("ns3::TcpSocket::InitialCwnd", UintegerValue(g_windowSegments));
    Config::SetDefault("ns3::TcpSocket::SndBufSize", UintegerValue(8 * 1024 * 1024));
    Config::SetDefault("ns3::TcpSocket::RcvBufSize", UintegerValue(8 * 1024 * 1024));
    Config::SetDefault("ns3::TcpSocket::DelAckCount", UintegerValue(1));
    Config::SetDefault("ns3::TcpSocket::TcpNoDelay", BooleanValue(true));

    NodeContainer nodes;
    nodes.Create(2);

    PointToPointHelper p2p;
    p2p.SetDeviceAttribute("DataRate", StringValue("10Mbps"));
    p2p.SetDeviceAttribute("Mtu", UintegerValue(9000));
    p2p.SetQueue("ns3::DropTailQueue", "MaxSize", StringValue("10000p"));
    double oneWayMs = (opt.section == "6.2") ? 30.0 : 24.0;
    std::ostringstream delay;
    delay << oneWayMs << "ms";
    p2p.SetChannelAttribute("Delay", StringValue(delay.str()));
    NetDeviceContainer devices = p2p.Install(nodes);

    InternetStackHelper internet;
    internet.Install(nodes);

    Ipv4AddressHelper ipv4;
    ipv4.SetBase("10.1.1.0", "255.255.255.0");
    Ipv4InterfaceContainer ifaces = ipv4.Assign(devices);

    Ptr<NetDevice> rxDev = devices.Get(1);
    Ptr<PointToPointNetDevice> rxP2p = DynamicCast<PointToPointNetDevice>(rxDev);
    Ptr<DataOnlyErrorModel> errorModel = CreateObject<DataOnlyErrorModel>();
    errorModel->SetBer((opt.section == "6.2") ? 0.0 : opt.ber);
    errorModel->SetDeterministicDrops(deterministicDrops);
    errorModel->SetStream(1);
    rxP2p->SetReceiveErrorModel(errorModel);
    rxP2p->TraceConnectWithoutContext("MacRx", MakeCallback(&OnMacRx));

    Ipv4Address rxAddress = ifaces.GetAddress(1);
    double startTime = 0.0;

    uint32_t streams = (opt.section == "6.3") ? 2 : 1;
    std::vector<Ptr<BenchReceiver>> receivers;
    std::vector<Ptr<BenchSender>> senders;

    for (uint32_t i = 0; i < streams; ++i)
    {
        uint16_t port = static_cast<uint16_t>(9000 + i);
        Ptr<BenchReceiver> recv = CreateObject<BenchReceiver>();
        recv->SetPort(port);
        recv->SetStartTime(Seconds(startTime));
        nodes.Get(1)->AddApplication(recv);
        receivers.push_back(recv);
    }
    for (uint32_t i = 0; i < streams; ++i)
    {
        uint16_t port = static_cast<uint16_t>(9000 + i);
        Ptr<BenchSender> send = CreateObject<BenchSender>();
        send->SetRemote(rxAddress, port);
        send->SetSendSize(g_mss);
        if (opt.section == "6.3")
        {
            send->SetMaxBytes(0); // infinite stream
        }
        else
        {
            send->SetMaxBytes(g_stats.targetFileBytes);
        }
        send->SetStartTime(Seconds(startTime));
        nodes.Get(0)->AddApplication(send);
        senders.push_back(send);
    }

    Simulator::Stop(Seconds(g_simLimit));
    Simulator::Run();
    Time finalTime = Simulator::Now();
    Simulator::Destroy();

    PrintRow(finalTime);
    return 0;
}
