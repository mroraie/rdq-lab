"""Receiver-driven ARQ over a single UDP flow."""

from collections import OrderedDict
from dataclasses import dataclass
from struct import Struct
import zlib


SNACK, DATA = 1, 2
# Type, chunk sequence number, request attempt, SNACK timestamp, cumulative ACK.
HEADER = Struct("!BIIII")
CHECKSUM = Struct("!I")  # CRC32 of the header fields and payload.
HEADER_SIZE = HEADER.size + CHECKSUM.size
CHUNK_SIZE = 1024
WINDOW = 4
RTO_NS = 60_000_000
RTO_MIN_NS = RTO_NS
RTO_MAX_NS = 1_000_000_000
RTO_GRANULARITY_NS = 1_000_000
MAX_RETRIES = 8
ACK_NONE = 0xFFFFFFFF  # Sentinel for "nothing delivered yet".


def encode_packet(kind, seq, attempt, payload=b"", timestamp=0, cumulative_ack=ACK_NONE):
    if cumulative_ack is None:
        cumulative_ack = ACK_NONE
    header = HEADER.pack(
        kind,
        seq,
        attempt,
        timestamp & 0xFFFFFFFF,
        cumulative_ack & 0xFFFFFFFF,
    )
    checksum = zlib.crc32(header + payload) & 0xFFFFFFFF
    return header + CHECKSUM.pack(checksum) + payload


def decode_packet_full(datagram):
    datagram = bytes(datagram)
    if len(datagram) < HEADER_SIZE:
        return None
    header = datagram[:HEADER.size]
    (checksum,) = CHECKSUM.unpack_from(datagram, HEADER.size)
    payload = datagram[HEADER_SIZE:]
    if zlib.crc32(header + payload) & 0xFFFFFFFF != checksum:
        return None
    kind, seq, attempt, timestamp, cumulative_ack = HEADER.unpack(header)
    return kind, seq, attempt, timestamp, cumulative_ack, payload


def decode_packet(datagram):
    """Compatibility wrapper returning the original four-field tuple."""
    packet = decode_packet_full(datagram)
    if packet is None:
        return None
    kind, seq, attempt, _timestamp, _cumulative_ack, payload = packet
    return kind, seq, attempt, payload


class Sender:
    """Serve immutable chunks on demand and reclaim fully acknowledged data."""

    def __init__(self, chunks, send, log=None, wire_send=None):
        self.chunks = list(chunks)
        self.sizes = [len(chunk) for chunk in self.chunks]
        self.offsets = []
        total = 0
        for size in self.sizes:
            self.offsets.append(total)
            total += size
        self.total_bytes = total
        self.send = send
        self.wire_send = wire_send
        self.log = log or (lambda message: None)
        self.corrupted = 0
        self.rejected = 0
        self.freed = 0
        self.base = 0
        self.max_ack = -1
        self.last_attempt: dict[int, int] = {}
        self.released_at_teardown = 0
        self.closed = False

    @property
    def retained(self):
        return sum(chunk is not None for chunk in self.chunks)

    def _release_acked(self):
        if self.max_ack < 0:
            return
        while self.base < len(self.chunks):
            size = self.sizes[self.base]
            last_byte = self.offsets[self.base] + size - 1
            if size > 0 and last_byte <= self.max_ack:
                self.chunks[self.base] = None
                self.freed += 1
                self.base += 1
            elif size == 0:
                self.chunks[self.base] = None
                self.freed += 1
                self.base += 1
            else:
                break

    def teardown(self):
        """Release the still-buffered tail at connection teardown."""
        if self.closed:
            return 0
        released = 0
        for index, chunk in enumerate(self.chunks):
            if chunk is not None:
                self.chunks[index] = None
                released += 1
        self.released_at_teardown = released
        self.closed = True
        return released

    def receive(self, datagram):
        packet = decode_packet_full(datagram)
        if packet is None:
            self.corrupted += 1
            self.log("ignore corrupted packet")
            return
        kind, seq, attempt, timestamp, cumulative_ack, payload = packet
        if (
            kind != SNACK
            or payload
            or attempt == 0
            or seq >= len(self.chunks)
        ):
            self.rejected += 1
            return
        ack = None if cumulative_ack == ACK_NONE else cumulative_ack
        if ack is not None and (self.total_bytes == 0 or ack >= self.total_bytes):
            self.rejected += 1
            return
        if ack is not None and ack > self.max_ack:
            self.max_ack = ack
            self._release_acked()
        if seq < self.base or self.chunks[seq] is None:
            self.rejected += 1
            return
        previous = self.last_attempt.get(seq, 0)
        if attempt < previous:
            self.rejected += 1
            return
        self.last_attempt[seq] = max(previous, attempt)
        chunk = self.chunks[seq]
        if self.wire_send is not None:
            self.wire_send(DATA, seq, attempt, chunk, timestamp, ACK_NONE)
        else:
            self.send(DATA, seq, attempt, chunk)


@dataclass
class Request:
    """One Expected Arrival Queue (EAQ) entry from RDQ Table 1."""

    seq: int
    attempt: int
    sent_ns: int
    ooo: int = 0
    retry_reason: str | None = None

    @property
    def SEQ(self):
        return self.seq

    @property
    def TS(self):
        return self.sent_ns

    @property
    def RTX(self):
        return self.retry_reason is not None

    @property
    def OOO(self):
        return self.ooo

    @property
    def later_responses(self):
        return self.ooo

    @later_responses.setter
    def later_responses(self, value):
        self.ooo = value


class Receiver:
    """Track requests in transmission order and deliver data in file order."""

    def __init__(self, file_size, send, now, set_timer, log, wire_send=None):
        self.file_size = file_size
        self.chunk_count = (file_size + CHUNK_SIZE - 1) // CHUNK_SIZE
        self.send = send
        self.wire_send = wire_send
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
        self.rto_ns = RTO_NS
        self.srtt_ns = None
        self.rttvar_ns = None

    @property
    def RCV_UNA(self):
        return next(iter(self.eaq)) if self.eaq else None

    @property
    def RCV_NXT(self):
        return self.next_request

    @property
    def RCV_ACK(self):
        return len(self.delivered) - 1 if self.delivered else None

    @property
    def RCV_END(self):
        return next(reversed(self.eaq)) if self.eaq else None

    @property
    def una(self):
        return self.RCV_UNA

    @property
    def nxt(self):
        return self.RCV_NXT

    @property
    def ack(self):
        return self.RCV_ACK

    @property
    def end(self):
        return self.RCV_END

    @property
    def rto_ms(self):
        return self.rto_ns / 1_000_000

    @property
    def srtt_ms(self):
        return None if self.srtt_ns is None else self.srtt_ns / 1_000_000

    def _send_snack(self, seq, attempt, sent_ns):
        ack = self.RCV_ACK
        cumulative_ack = ACK_NONE if ack is None else ack
        if self.wire_send is not None:
            self.wire_send(
                SNACK,
                seq,
                attempt,
                b"",
                sent_ns & 0xFFFFFFFF,
                cumulative_ack,
            )
        else:
            self.send(SNACK, seq, attempt)

    def start(self):
        self.started_ns = self.now()
        self._continue_transfer()

    def _update_rtt(self, rtt_ns):
        rtt_ns = max(0, rtt_ns)
        if self.srtt_ns is None:
            self.srtt_ns = float(rtt_ns)
            self.rttvar_ns = float(rtt_ns) / 2.0
        else:
            self.rttvar_ns = (
                0.75 * self.rttvar_ns + 0.25 * abs(self.srtt_ns - rtt_ns)
            )
            self.srtt_ns = 0.875 * self.srtt_ns + 0.125 * rtt_ns
        rto = self.srtt_ns + max(RTO_GRANULARITY_NS, 4.0 * self.rttvar_ns)
        self.rto_ns = min(RTO_MAX_NS, max(RTO_MIN_NS, int(round(rto))))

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
            attempt = request.attempt + 1
            del self.eaq[seq]
            sent_ns = self.now()
            self.eaq[seq] = Request(seq, attempt, sent_ns)
            self.log(f"retry {request.retry_reason} seq={seq} attempt={attempt}")
            self._send_snack(seq, attempt, sent_ns)

        while len(self.eaq) < WINDOW and self.next_request < self.chunk_count:
            seq = self.next_request
            sent_ns = self.now()
            self.next_request += 1
            self.eaq[seq] = Request(seq, 1, sent_ns)
            self._send_snack(seq, 1, sent_ns)

        if self.eaq:
            head = next(iter(self.eaq.values()))
            if head is not self.timer_head:
                # Restart on a new head, even if it was issued in the same burst.
                self.timer_head = head
                self.set_timer(self.rto_ns)
        else:
            self.timer_head = None
            self.set_timer(None)
            self.completed_ns = self.now()
            self.log(f"complete bytes={len(self.delivered)}")

    def receive(self, datagram):
        if self.failure:
            return
        packet = decode_packet_full(datagram)
        if packet is None:
            self.corrupted += 1
            self.log("ignore corrupted packet")
            return
        kind, seq, attempt, timestamp, _cumulative_ack, payload = packet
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
        matched_attempt = attempt == request.attempt
        matched_timestamp = matched_attempt and (
            timestamp == (request.sent_ns & 0xFFFFFFFF)
        )
        gap_events = []
        rtt_ns = None
        if matched_attempt:
            if matched_timestamp:
                rtt_ns = self.now() - request.sent_ns
                self._update_rtt(rtt_ns)
            threshold = 3 if self.state == "OPEN" else 1
            gap_state = self.state
            for earlier_seq, earlier in self.eaq.items():
                if earlier_seq == seq:
                    break
                earlier.ooo += 1
                if earlier.ooo >= threshold:
                    earlier.retry_reason = "order"
                    gap_events.append((earlier_seq, earlier.ooo, threshold, gap_state))

        del self.eaq[seq]
        self.consecutive_timeouts = 0
        if seq == self.recovery_point:
            self.state = "OPEN"
            self.recovery_point = None

        if matched_attempt:
            if matched_timestamp:
                self.log(f"{arrival} rtt_ms={rtt_ns / 1e6:.6f}")
            else:
                self.log(f"{arrival} [timestamp mismatch]")
        else:
            self.log(f"{arrival} [older attempt]")
        for earlier_seq, ooo, threshold, gap_state in gap_events:
            self.log(
                f"EAQ gap seq={earlier_seq} later_responses={ooo} "
                f"threshold={threshold} state={gap_state}"
            )

        self.buffer[seq] = payload
        while self.next_delivery in self.buffer:
            chunk = self.buffer.pop(self.next_delivery)
            self.delivered.extend(chunk)
            self.log(f"deliver seq={self.next_delivery}")
            self.next_delivery += 1
        self._continue_transfer()

    def timeout(self):
        if not self.eaq or self.failure:
            return
        self.state = "TIMEOUT"
        self.consecutive_timeouts += 1
        self.rto_ns = min(self.rto_ns * 2, RTO_MAX_NS)
        self.recovery_point = next(iter(self.eaq))
        self.eaq[self.recovery_point].retry_reason = "timeout"
        if self.consecutive_timeouts >= 2:
            for request in self.eaq.values():
                request.retry_reason = "timeout"
        self.log(f"RTO head={self.recovery_point} consecutive={self.consecutive_timeouts}")
        self._continue_transfer()
