"""Protocol constants shared by the RDQ modules."""

SNACK, DATA = 1, 2
CHUNK_SIZE = 1024
WINDOW = 4
RTO_NS = 60_000_000
RTO_MIN_NS = RTO_NS
RTO_MAX_NS = 1_000_000_000
RTO_GRANULARITY_NS = 1_000_000
MAX_RETRIES = 8
ACK_NONE = 0xFFFFFFFF  # Sentinel for "nothing delivered yet".
