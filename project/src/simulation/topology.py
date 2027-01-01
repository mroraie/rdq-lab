"""ns-3 point-to-point topology and UDP socket setup."""

from rdq.config import CONFIG, simulator_hosts

_SIMULATION = CONFIG["simulation"]
_LINK = _SIMULATION["link"]

START_MS = _SIMULATION["start_ms"]
START_NS = START_MS * 1_000_000
PORTS = tuple(_SIMULATION["ports"])
LINK_DATA_RATE = f"{_LINK['data_rate_mbps']:g}Mbps"
LINK_DELAY = f"{_LINK['delay_ms']:g}ms"
LINK_MTU = _LINK["mtu_bytes"]
NETWORK_BASE = _SIMULATION["network"]["base"]
NETWORK_MASK = _SIMULATION["network"]["mask"]
HOSTS = simulator_hosts()


class Topology:
    __slots__ = ("sockets", "loss_models", "devices", "endpoints")

    def __init__(self, sockets, loss_models, devices, endpoints):
        self.sockets = sockets
        self.loss_models = loss_models
        self.devices = devices
        self.endpoints = endpoints


def create_topology(ns, bridge):
    nodes = ns.NodeContainer()
    nodes.Create(2)
    link = ns.PointToPointHelper()
    link.SetDeviceAttribute("DataRate", ns.StringValue(LINK_DATA_RATE))
    link.SetChannelAttribute("Delay", ns.StringValue(LINK_DELAY))
    link.SetDeviceAttribute("Mtu", ns.UintegerValue(LINK_MTU))
    devices = link.Install(nodes)
    loss_models = [bridge.InstallLoss(devices.Get(i)) for i in range(2)]
    ns.InternetStackHelper().Install(nodes)
    addresses = ns.Ipv4AddressHelper()
    addresses.SetBase(ns.Ipv4Address(NETWORK_BASE), ns.Ipv4Mask(NETWORK_MASK))
    interfaces = addresses.Assign(devices)

    socket_type = ns.TypeId.LookupByName("ns3::UdpSocketFactory")
    sockets = [ns.Socket.CreateSocket(nodes.Get(i), socket_type) for i in range(2)]
    endpoints = [
        ns.InetSocketAddress(ns.Ipv4Address(HOSTS[i]), PORTS[i])
        for i in range(2)
    ]
    if tuple(str(interfaces.GetAddress(i)) for i in range(2)) != HOSTS:
        raise RuntimeError("configured simulation hosts do not match assigned addresses")
    for i, socket in enumerate(sockets):
        if not bridge.BindAndConnect(socket, endpoints[i], endpoints[1 - i]):
            raise RuntimeError(f"could not bind or connect UDP socket on node {i}")
    return Topology(sockets, loss_models, devices, endpoints)
