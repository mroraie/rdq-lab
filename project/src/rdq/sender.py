"""RDQ sender: serve immutable chunks on demand and reclaim acknowledged data."""

from .constants import ACK_NONE, DATA, SNACK
from .packet import decode_packet_full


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
