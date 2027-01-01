"""Receiver reassembly buffer and contiguous delivery."""


class ReceiveBuffer(dict):
    """Hold out-of-order payloads until they can be delivered in order."""

    def store(self, seq, payload):
        self[seq] = payload

    def is_duplicate(self, seq, next_delivery):
        return seq < next_delivery or seq in self

    def deliver_contiguous(self, receiver):
        while receiver.next_delivery in self:
            chunk = self.pop(receiver.next_delivery)
            receiver.delivered.extend(chunk)
            receiver.log(f"deliver seq={receiver.next_delivery}")
            receiver.next_delivery += 1
