"""RDQ receiver: request data in window, reassemble, and drive retries."""

from .buffer import ReceiveBuffer
from .constants import (
    ACK_NONE,
    CHUNK_SIZE,
    DATA,
    GAP_THRESHOLD_OPEN,
    GAP_THRESHOLD_RECOVERY,
    MAX_RETRIES,
    RTO_NS,
    SNACK,
    TIMEOUT_ALL_RETRY_AFTER,
    WINDOW,
)
from .eaq import ExpectedArrivalQueue, Request
from .packet import decode_packet_full
from .timer import backoff_rto, update_rtt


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
        self.eaq = ExpectedArrivalQueue()
        self.buffer = ReceiveBuffer()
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
        return self.eaq.una

    @property
    def RCV_NXT(self):
        return self.next_request

    @property
    def RCV_ACK(self):
        return len(self.delivered) - 1 if self.delivered else None

    @property
    def RCV_END(self):
        return self.eaq.end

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
        self.rto_ns, self.srtt_ns, self.rttvar_ns = update_rtt(
            self.srtt_ns, self.rttvar_ns, rtt_ns
        )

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
            self.eaq.delete(seq)
            sent_ns = self.now()
            self.eaq.add(seq, Request(seq, attempt, sent_ns))
            self.log(f"retry {request.retry_reason} seq={seq} attempt={attempt}")
            self._send_snack(seq, attempt, sent_ns)

        while len(self.eaq) < WINDOW and self.next_request < self.chunk_count:
            seq = self.next_request
            sent_ns = self.now()
            self.next_request += 1
            self.eaq.add(seq, Request(seq, 1, sent_ns))
            self._send_snack(seq, 1, sent_ns)

        if self.eaq:
            head = self.eaq.head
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
        if self.buffer.is_duplicate(seq, self.next_delivery):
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
            threshold = (
                GAP_THRESHOLD_OPEN
                if self.state == "OPEN"
                else GAP_THRESHOLD_RECOVERY
            )
            gap_state = self.state
            gap_events = [
                (earlier_seq, ooo, limit, gap_state)
                for earlier_seq, ooo, limit in self.eaq.mark_order_gaps(
                    seq, threshold
                )
            ]

        self.eaq.delete(seq)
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

        self.buffer.store(seq, payload)
        self.buffer.deliver_contiguous(self)
        self._continue_transfer()

    def timeout(self):
        if not self.eaq or self.failure:
            return
        self.state = "TIMEOUT"
        self.consecutive_timeouts += 1
        self.rto_ns = backoff_rto(self.rto_ns)
        self.recovery_point = self.eaq.una
        self.eaq[self.recovery_point].retry_reason = "timeout"
        if self.consecutive_timeouts >= TIMEOUT_ALL_RETRY_AFTER:
            for request in self.eaq.values():
                request.retry_reason = "timeout"
        self.log(f"RTO head={self.recovery_point} consecutive={self.consecutive_timeouts}")
        self._continue_transfer()
