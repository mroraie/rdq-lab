"""Unit tests for the pure protocol logic in core/."""

import heapq
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core import (
    CHUNK_SIZE,
    DATA,
    RTO_NS,
    SNACK,
    Receiver,
    Sender,
    decode_packet,
    encode_packet,
)


def sample_input():
    return b"".join(
        ((index * 37) % 256).to_bytes(1, "big") for index in range(11_744)
    )


class PacketTests(unittest.TestCase):
    def test_round_trip(self):
        raw = encode_packet(DATA, 7, 2, b"payload")
        self.assertEqual(decode_packet(raw), (DATA, 7, 2, b"payload"))

    def test_corrupted_payload_is_rejected(self):
        raw = bytearray(encode_packet(DATA, 3, 1, b"payload"))
        raw[-1] ^= 0x01
        self.assertIsNone(decode_packet(raw))

    def test_corrupted_header_is_rejected(self):
        raw = bytearray(encode_packet(SNACK, 0, 1))
        raw[0] ^= 0x01
        self.assertIsNone(decode_packet(raw))

    def test_truncated_datagram_is_rejected(self):
        self.assertIsNone(decode_packet(b"short"))


class SenderTests(unittest.TestCase):
    def test_serves_valid_request(self):
        sent = []
        sender = Sender([b"zero", b"one"], lambda *args: sent.append(args))
        sender.receive(encode_packet(SNACK, 1, 1))
        self.assertEqual(sent, [(DATA, 1, 1, b"one")])

    def test_ignores_corrupted_and_invalid_requests(self):
        sent = []
        sender = Sender([b"zero", b"one"], lambda *args: sent.append(args))
        corrupted = bytearray(encode_packet(SNACK, 0, 1))
        corrupted[-1] ^= 0x01
        sender.receive(corrupted)
        sender.receive(encode_packet(SNACK, 2, 1))
        sender.receive(encode_packet(SNACK, 0, 0))
        sender.receive(encode_packet(DATA, 0, 1, b"x"))
        self.assertEqual(sent, [])
        self.assertEqual(sender.corrupted, 1)


class ReceiverTimeoutTests(unittest.TestCase):
    def test_two_stage_timeout(self):
        sent = []
        timers = []
        logs = []
        receiver = Receiver(
            file_size=4096,
            send=lambda *args: sent.append(args),
            now=lambda: 0,
            set_timer=timers.append,
            log=logs.append,
        )
        receiver.start()
        self.assertEqual(
            [(kind, seq, attempt) for kind, seq, attempt in sent],
            [(SNACK, 0, 1), (SNACK, 1, 1), (SNACK, 2, 1), (SNACK, 3, 1)],
        )

        receiver.timeout()
        self.assertEqual(receiver.state, "TIMEOUT")
        self.assertEqual(receiver.timeout_retries, 1)
        self.assertEqual(sent[-1], (SNACK, 0, 2))

        before = len(sent)
        receiver.timeout()
        retried = {(seq, attempt) for _, seq, attempt in sent[before:]}
        self.assertEqual(receiver.timeout_retries, 5)
        self.assertEqual(retried, {(0, 3), (1, 2), (2, 2), (3, 2)})
        self.assertIsNone(receiver.failure)


class LoopbackSim:
    def __init__(self, data, drop=(), corrupt=(), duplicate=()):
        self.now = 0
        self.chunks = [data[i:i + CHUNK_SIZE] for i in range(0, len(data), CHUNK_SIZE)]
        self.events = []
        self.counter = 0
        self.timer_token = 0
        self.logs = []
        self.drop = set(drop)
        self.corrupt = set(corrupt)
        self.duplicate = set(duplicate)
        self.sender = Sender(self.chunks, self._sender_send, self.logs.append)
        self.receiver = Receiver(
            len(data),
            self._receiver_send,
            lambda: self.now,
            self._set_timer,
            self.logs.append,
        )

    def _schedule(self, delay, action):
        self.counter += 1
        heapq.heappush(self.events, (self.now + delay, self.counter, action))

    def _deliver(self, endpoint, kind, seq, attempt, payload=b""):
        key = (kind, seq, attempt)
        if key in self.drop:
            return
        datagram = bytearray(encode_packet(kind, seq, attempt, payload))
        if key in self.corrupt:
            datagram[-1] ^= 0x01
        datagram = bytes(datagram)
        self._schedule(1, lambda: endpoint.receive(datagram))
        if key in self.duplicate:
            self._schedule(1, lambda: endpoint.receive(datagram))

    def _sender_send(self, kind, seq, attempt, payload=b""):
        self._deliver(self.receiver, kind, seq, attempt, payload)

    def _receiver_send(self, kind, seq, attempt, payload=b""):
        self._deliver(self.sender, kind, seq, attempt, payload)

    def _set_timer(self, delay_ns):
        self.timer_token += 1
        if delay_ns is not None:
            token = self.timer_token
            self._schedule(delay_ns, lambda: self._fire_timer(token))

    def _fire_timer(self, token):
        if token == self.timer_token:
            self.receiver.timeout()

    def run(self):
        self.receiver.start()
        steps = 0
        while (
            self.events
            and self.receiver.completed_ns is None
            and self.receiver.failure is None
        ):
            self.now, _, action = heapq.heappop(self.events)
            action()
            steps += 1
            if steps > 100_000:
                raise AssertionError("event limit reached")
        return self.receiver


class FullTransferTests(unittest.TestCase):
    def test_fault_scenarios(self):
        data = sample_input()
        last = len([data[i:i + CHUNK_SIZE] for i in range(0, len(data), CHUNK_SIZE)]) - 1
        scenarios = {
            "no-loss": {},
            "data-loss": {"drop": {(DATA, 0, 1)}},
            "retransmission-loss": {"drop": {(DATA, 0, 1), (DATA, 0, 2)}},
            "request-loss": {"drop": {(SNACK, 0, 1)}},
            "tail-loss": {"drop": {(DATA, last, 1)}},
            "duplicate-data": {"duplicate": {(DATA, 1, 1)}},
            "corrupt-data": {"corrupt": {(DATA, 0, 1)}},
            "corrupt-request": {"corrupt": {(SNACK, 0, 1)}},
        }
        for case, kwargs in scenarios.items():
            with self.subTest(case=case):
                sim = LoopbackSim(data, **kwargs)
                receiver = sim.run()
                self.assertIsNone(receiver.failure, case)
                self.assertIsNotNone(receiver.completed_ns, case)
                self.assertEqual(receiver.delivered, data, case)

        expected = {
            "no-loss": (0, 0, 0, 0, 0),
            "data-loss": (1, 0, 0, 0, 0),
            "retransmission-loss": (2, 0, 0, 0, 0),
            "request-loss": (1, 0, 0, 0, 0),
            "tail-loss": (0, 1, 0, 0, 0),
            "duplicate-data": (0, 0, 1, 0, 0),
            "corrupt-data": (1, 0, 0, 1, 0),
            "corrupt-request": (1, 0, 0, 0, 1),
        }
        for case, kwargs in scenarios.items():
            with self.subTest(case=case):
                sim = LoopbackSim(data, **kwargs)
                receiver = sim.run()
                observed = (
                    receiver.order_retries,
                    receiver.timeout_retries,
                    receiver.duplicates,
                    receiver.corrupted,
                    sim.sender.corrupted,
                )
                self.assertEqual(observed, expected[case], case)


if __name__ == "__main__":
    unittest.main()
