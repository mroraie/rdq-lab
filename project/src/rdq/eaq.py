"""Expected Arrival Queue entries and ordered gap tracking."""

from collections import OrderedDict
from dataclasses import dataclass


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


class ExpectedArrivalQueue(OrderedDict):
    """FIFO of outstanding requests with cumulative gap accounting."""

    def add(self, seq, request):
        self[seq] = request

    def delete(self, seq):
        del self[seq]

    @property
    def una(self):
        return next(iter(self)) if self else None

    @property
    def end(self):
        return next(reversed(self)) if self else None

    @property
    def head(self):
        return next(iter(self.values())) if self else None

    def mark_order_gaps(self, seq, threshold):
        """Count arrivals ahead of ``seq`` and flag retries at threshold."""
        events = []
        for earlier_seq, earlier in self.items():
            if earlier_seq == seq:
                break
            earlier.ooo += 1
            if earlier.ooo >= threshold:
                earlier.retry_reason = "order"
                events.append((earlier_seq, earlier.ooo, threshold))
        return events
