"""Protocol settings loaded from the centralized validated configuration."""

from .config import CONFIG

_PROTOCOL = CONFIG["protocol"]
_PACKET_TYPES = _PROTOCOL["packet_types"]
_RTO = _PROTOCOL["rto"]
_GAP = _PROTOCOL["gap_threshold"]

SNACK, DATA = _PACKET_TYPES["snack"], _PACKET_TYPES["data"]
ACK_NONE = _PROTOCOL["ack_none"]  # Sentinel for "nothing delivered yet".
CHUNK_SIZE = _PROTOCOL["chunk_size"]
WINDOW = _PROTOCOL["window"]
MAX_RETRIES = _PROTOCOL["max_retries"]
RTO_NS = round(_RTO["initial_ms"] * 1_000_000)
RTO_MIN_NS = round(_RTO["min_ms"] * 1_000_000)
RTO_MAX_NS = round(_RTO["max_ms"] * 1_000_000)
RTO_GRANULARITY_NS = round(_RTO["granularity_ms"] * 1_000_000)
RTT_SRTT_GAIN = _RTO["srtt_gain"]
RTT_SRTT_SAMPLE_GAIN = _RTO["srtt_sample_gain"]
RTT_RTTVAR_GAIN = _RTO["rttvar_gain"]
RTT_RTTVAR_SAMPLE_GAIN = _RTO["rttvar_sample_gain"]
RTT_VARIANCE_MULTIPLIER = _RTO["variance_multiplier"]
RTT_INITIAL_VARIANCE_DIVISOR = _RTO["initial_variance_divisor"]
GAP_THRESHOLD_OPEN = _GAP["open"]
GAP_THRESHOLD_RECOVERY = _GAP["recovery"]
TIMEOUT_ALL_RETRY_AFTER = _PROTOCOL["timeout"]["all_retry_after"]
