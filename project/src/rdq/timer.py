"""RTT estimation and retransmission timeout rules."""

from .constants import RTO_GRANULARITY_NS, RTO_MAX_NS, RTO_MIN_NS


def update_rtt(srtt_ns, rttvar_ns, sample_ns):
    sample_ns = max(0, sample_ns)
    if srtt_ns is None:
        srtt_ns = float(sample_ns)
        rttvar_ns = float(sample_ns) / 2.0
    else:
        rttvar_ns = 0.75 * rttvar_ns + 0.25 * abs(srtt_ns - sample_ns)
        srtt_ns = 0.875 * srtt_ns + 0.125 * sample_ns
    rto = srtt_ns + max(RTO_GRANULARITY_NS, 4.0 * rttvar_ns)
    rto_ns = min(RTO_MAX_NS, max(RTO_MIN_NS, int(round(rto))))
    return rto_ns, srtt_ns, rttvar_ns


def backoff_rto(rto_ns):
    return min(rto_ns * 2, RTO_MAX_NS)
