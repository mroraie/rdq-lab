"""Receiver-driven ARQ over a single UDP flow."""

from collections import OrderedDict
from dataclasses import dataclass
from struct import Struct
import zlib


SNACK, DATA = 1, 2
HEADER = Struct("!BII")  # Type, chunk sequence number, echoed request attempt.
CHECKSUM = Struct("!I")  # CRC32 of the header fields and payload.
HEADER_SIZE = HEADER.size + CHECKSUM.size
CHUNK_SIZE = 1024
WINDOW = 4
RTO_NS = 60_000_000
MAX_RETRIES = 8


def encode_packet(kind, seq, attempt, payload=b""):
    header = HEADER.pack(kind, seq, attempt)
    checksum = zlib.crc32(header + payload) & 0xFFFFFFFF
    return header + CHECKSUM.pack(checksum) + payload


def decode_packet(datagram):
    datagram = bytes(datagram)
    if len(datagram) < HEADER_SIZE:
        return None
    header = datagram[:HEADER.size]
    (checksum,) = CHECKSUM.unpack_from(datagram, HEADER.size)
    payload = datagram[HEADER_SIZE:]
    if zlib.crc32(header + payload) & 0xFFFFFFFF != checksum:
        return None
    kind, seq, attempt = HEADER.unpack(header)
    return kind, seq, attempt, payload


class Sender:
    """Serve immutable chunks on demand, with no sender-side recovery state."""

    def __init__(self, chunks, send, log=None):
        self.chunks = chunks
        self.send = send
        self.log = log or (lambda message: None)
        self.corrupted = 0

    def receive(self, datagram):
        packet = decode_packet(datagram)
        if packet is None:
            self.corrupted += 1
            self.log("ignore corrupted packet")
            return
        kind, seq, attempt, payload = packet
        if kind == SNACK and not payload and seq < len(self.chunks) and attempt > 0:
            self.send(DATA, seq, attempt, self.chunks[seq])


@dataclass
class Request:
    attempt: int
    sent_ns: int
    later_responses: int = 0
    retry_reason: str | None = None


class Receiver:
    """Track requests in transmission order and deliver data in file order."""

    def __init__(self, file_size, send, now, set_timer, log):
        self.file_size = file_size
        self.chunk_count = (file_size + CHUNK_SIZE - 1) // CHUNK_SIZE
        self.send = send
        self.now = now
        self.set_timer = set_timer
        self.log = log
        self.eaq: OrderedDict[int, Request] = OrderedDict()
        self.buffer: dict[int, bytes] = {}
        self.delivered = bytearray()
        self.next_request = 0
        self.next_delivery = 0
        self.state = "OPEN"
        self.recovery_point = None
        self.timer_head = None
        self.consecutive_timeouts = 0
        self.order_retries = 0
        self.timeout_retries = 0
        self.duplicates = 0
        self.corrupted = 0
        self.started_ns = None
        self.completed_ns = None
        self.failure = None

    def start(self):
        self.started_ns = self.now()
        self._continue_transfer()

    def _request(self, seq, attempt):
        self.eaq[seq] = Request(attempt, self.now())
        self.send(SNACK, seq, attempt)

    def _continue_transfer(self):
        # NextSeq first serves marked entries in EAQ order. A retry goes to the tail.
        for seq, request in list(self.eaq.items()):
            if request.retry_reason is None:
                continue
            if request.attempt > MAX_RETRIES:
                self.failure = f"retry limit reached for chunk {seq}"
                self.log(self.failure)
                self.set_timer(None)
                return
            if request.retry_reason == "timeout":
                self.timeout_retries += 1
            else:
                self.order_retries += 1
                if self.state == "OPEN":
                    self.state = "RECOVERY"
                    self.recovery_point = seq
            del self.eaq[seq]
            self.log(f"retry {request.retry_reason} seq={seq} attempt={request.attempt + 1}")
            self._request(seq, request.attempt + 1)

        while len(self.eaq) < WINDOW and self.next_request < self.chunk_count:
            self._request(self.next_request, 1)
            self.next_request += 1

        if self.eaq:
            head = next(iter(self.eaq.values()))
            if head is not self.timer_head:
                # Restart on a new head, even if it was issued in the same burst.
                self.timer_head = head
                self.set_timer(RTO_NS)
        else:
            self.timer_head = None
            self.set_timer(None)
            self.completed_ns = self.now()
            self.log(f"complete bytes={len(self.delivered)}")

    def receive(self, datagram):
        if self.failure:
            return
        packet = decode_packet(datagram)
        if packet is None:
            self.corrupted += 1
            self.log("ignore corrupted packet")
            return
        kind, seq, attempt, payload = packet
        if kind != DATA or seq >= self.chunk_count or attempt == 0:
            return
        expected = min(CHUNK_SIZE, self.file_size - seq * CHUNK_SIZE)
        if len(payload) != expected:
            return
        if seq < self.next_delivery or seq in self.buffer:
            self.duplicates += 1
            self.log(f"ignore duplicate DATA seq={seq} attempt={attempt}")
            return
        request = self.eaq.get(seq)
        if request is None or attempt > request.attempt:
            return

        arrival = f"receive DATA seq={seq} attempt={attempt}"
        if attempt == request.attempt:
            self.log(f"{arrival} rtt_ms={(self.now() - request.sent_ns) / 1e6:.6f}")
            threshold = 3 if self.state == "OPEN" else 1
            for earlier_seq, earlier in self.eaq.items():
                if earlier_seq == seq:
                    break
                earlier.later_responses += 1
                if earlier.later_responses >= threshold:
                    earlier.retry_reason = "order"
                    self.log(f"EAQ gap seq={earlier_seq} later_responses={earlier.later_responses} "
                             f"threshold={threshold} state={self.state}")
        else:
            self.log(f"{arrival} [older attempt]")

        # A late response can still fill its chunk, but its old position is gone.
        del self.eaq[seq]
        self.consecutive_timeouts = 0
        if seq == self.recovery_point:
            self.state = "OPEN"
            self.recovery_point = None

        self.buffer[seq] = payload
        while self.next_delivery in self.buffer:
            self.delivered.extend(self.buffer.pop(self.next_delivery))
            self.log(f"deliver seq={self.next_delivery}")
            self.next_delivery += 1
        self._continue_transfer()

    def timeout(self):
        if not self.eaq or self.failure:
            return
        self.state = "TIMEOUT"
        self.consecutive_timeouts += 1
        self.recovery_point = next(iter(self.eaq))
        self.log(f"RTO head={self.recovery_point} consecutive={self.consecutive_timeouts}")
        self.eaq[self.recovery_point].retry_reason = "timeout"
        if self.consecutive_timeouts >= 2:
            for request in self.eaq.values():
                request.retry_reason = "timeout"
        self._continue_transfer()
