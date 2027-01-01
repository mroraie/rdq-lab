"""RTT estimation and retransmission timeout rules."""

from .constants import (
    RTO_GRANULARITY_NS,
    RTO_MAX_NS,
    RTO_MIN_NS,
    RTT_INITIAL_VARIANCE_DIVISOR,
    RTT_RTTVAR_GAIN,
    RTT_RTTVAR_SAMPLE_GAIN,
    RTT_SRTT_GAIN,
    RTT_SRTT_SAMPLE_GAIN,
    RTT_VARIANCE_MULTIPLIER,
)


def update_rtt(srtt_ns, rttvar_ns, sample_ns):
    sample_ns = max(0, sample_ns)
    if srtt_ns is None:
        srtt_ns = float(sample_ns)
        rttvar_ns = float(sample_ns) / RTT_INITIAL_VARIANCE_DIVISOR
    else:
        rttvar_ns = (
            RTT_RTTVAR_GAIN * rttvar_ns
            + RTT_RTTVAR_SAMPLE_GAIN * abs(srtt_ns - sample_ns)
        )
        srtt_ns = (
            RTT_SRTT_GAIN * srtt_ns
            + RTT_SRTT_SAMPLE_GAIN * sample_ns
        )
    rto = srtt_ns + max(
        RTO_GRANULARITY_NS, RTT_VARIANCE_MULTIPLIER * rttvar_ns
    )
    rto_ns = min(RTO_MAX_NS, max(RTO_MIN_NS, int(round(rto))))
    return rto_ns, srtt_ns, rttvar_ns


def backoff_rto(rto_ns):
    return min(rto_ns * 2, RTO_MAX_NS)
