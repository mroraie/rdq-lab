"""ns-3 point-to-point topology and UDP socket setup."""

START_MS = 1
START_NS = START_MS * 1_000_000
PORTS = (9000, 9001)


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
    return Topology(sockets, loss_models, devices, endpoints)
