"""Focused tests for the RDQ receiver state model and extended wire header."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core import (
    ACK_NONE,
    CHUNK_SIZE,
    DATA,
    HEADER_SIZE,
    RTO_NS,
    SNACK,
    Receiver,
    Sender,
    decode_packet,
    decode_packet_full,
    encode_packet,
)


class ExtendedPacketTests(unittest.TestCase):
    def test_extended_header_round_trip_and_four_tuple_wrapper(self):
        raw = encode_packet(
            SNACK,
            5,
            2,
            b"",
            timestamp=123456,
            cumulative_ack=2047,
        )
        self.assertEqual(len(raw), HEADER_SIZE)
        self.assertEqual(
            decode_packet_full(raw),
            (SNACK, 5, 2, 123456, 2047, b""),
        )
        self.assertEqual(decode_packet(raw), (SNACK, 5, 2, b""))

        empty_ack = decode_packet_full(encode_packet(SNACK, 0, 1))
        self.assertEqual(empty_ack[4], ACK_NONE)

    def test_extended_header_crc_covers_new_fields(self):
        raw = bytearray(encode_packet(DATA, 1, 1, b"payload", timestamp=7,
                                      cumulative_ack=99))
        raw[HEADER_SIZE - 6] ^= 0x01  # timestamp field
        self.assertIsNone(decode_packet_full(raw))
        self.assertIsNone(decode_packet(raw))


class SenderReclamationTests(unittest.TestCase):
    def make_sender(self, chunks, sent):
        return Sender(
            chunks,
            lambda *args: sent.append(("legacy",) + args),
            wire_send=lambda kind, seq, attempt, payload=b"", timestamp=0,
            cumulative_ack=ACK_NONE: sent.append(
                (kind, seq, attempt, payload, timestamp, cumulative_ack)
            ),
        )

    def test_reclaims_only_fully_acked_prefix_and_echoes_timestamp(self):
        chunks = [b"a" * 1024, b"b" * 1024, b"c" * 10]
        sent = []
        sender = self.make_sender(chunks, sent)

        # ACK 1024 covers byte 1024 (mid chunk 1): only chunk 0 is complete.
        sender.receive(
            encode_packet(SNACK, 2, 1, timestamp=111, cumulative_ack=1024)
        )
        self.assertEqual(sender.freed, 1)
        self.assertIsNone(sender.chunks[0])
        self.assertIsNotNone(sender.chunks[1])
        self.assertEqual(sent[-1], (DATA, 2, 1, b"c" * 10, 111, ACK_NONE))

        # ACK 2047 completes chunk 1 but not the short final chunk.
        sender.receive(
            encode_packet(SNACK, 2, 2, timestamp=222, cumulative_ack=2047)
        )
        self.assertEqual(sender.freed, 2)
        self.assertEqual(sender.retained, 1)
        self.assertEqual(sent[-1], (DATA, 2, 2, b"c" * 10, 222, ACK_NONE))

        # The unacknowledged final tail survives until teardown.
        self.assertEqual(sender.teardown(), 1)
        self.assertEqual(sender.retained, 0)
        self.assertEqual(sender.freed, 2)
        self.assertEqual(sender.released_at_teardown, 1)

    def test_rejects_stale_bad_and_impossible_requests(self):
        chunks = [b"a" * 1024, b"b" * 1024, b"c" * 10]
        total = sum(len(chunk) for chunk in chunks)
        sent = []
        sender = self.make_sender(chunks, sent)

        sender.receive(
            encode_packet(SNACK, 2, 1, timestamp=5, cumulative_ack=ACK_NONE)
        )
        sender.receive(
            encode_packet(SNACK, 2, 3, timestamp=6, cumulative_ack=ACK_NONE)
        )
        self.assertEqual(len(sent), 2)

        # Older attempt is stale after attempt 3 has been served.
        sender.receive(
            encode_packet(SNACK, 2, 2, timestamp=7, cumulative_ack=ACK_NONE)
        )
        # Out-of-range sequence, zero attempt, non-SNACK, and payload.
        sender.receive(encode_packet(SNACK, 3, 1))
        sender.receive(encode_packet(SNACK, 1, 0))
        sender.receive(encode_packet(DATA, 1, 1, b"x"))
        sender.receive(encode_packet(SNACK, 1, 1, b"junk"))
        # ACK equal to file size is impossible (max valid is total - 1).
        sender.receive(
            encode_packet(SNACK, 1, 4, timestamp=8, cumulative_ack=total)
        )
        self.assertEqual(len(sent), 2)
        self.assertEqual(sender.freed, 0)

        corrupted = bytearray(encode_packet(SNACK, 1, 5))
        corrupted[-1] ^= 0x01
        sender.receive(corrupted)
        self.assertEqual(sender.corrupted, 1)
        self.assertEqual(len(sent), 2)

        # A request for data that this valid cumulative ACK covers is rejected
        # after the safe prefix release.
        sender.receive(
            encode_packet(SNACK, 0, 1, timestamp=9,
                          cumulative_ack=total - 1)
        )
        self.assertEqual(sender.freed, 3)
        self.assertEqual(sender.retained, 0)
        self.assertEqual(len(sent), 2)
        self.assertEqual(sender.rejected, 7)


class ReceiverHarness:
    def __init__(self, file_size):
        self.now = 0
        self.sent = []
        self.send_states = []
        self.timers = []
        self.logs = []
        self.snapshots = []
        self.receiver = Receiver(
            file_size,
            self._legacy_send,
            lambda: self.now,
            self.timers.append,
            self._log,
            wire_send=self._wire_send,
        )

    def _legacy_send(self, *args):
        raise AssertionError("wire_send should bypass the legacy callback")

    def _wire_send(self, kind, seq, attempt, payload=b"", timestamp=0,
                   cumulative_ack=ACK_NONE):
        self.sent.append(
            (kind, seq, attempt, payload, timestamp, cumulative_ack)
        )
        receiver = self.receiver
        self.send_states.append(
            {
                "kind": kind,
                "seq": seq,
                "attempt": attempt,
                "timestamp": timestamp,
                "ack_field": cumulative_ack,
                "una": receiver.RCV_UNA,
                "nxt": receiver.RCV_NXT,
                "ack": receiver.RCV_ACK,
                "end": receiver.RCV_END,
                "rto_ns": receiver.rto_ns,
                "eaq": [
                    (request.SEQ, request.TS, request.RTX, request.OOO)
                    for request in receiver.eaq.values()
                ],
            }
        )

    def _log(self, message):
        self.logs.append(message)
        receiver = self.receiver
        if receiver is None:
            return
        self.snapshots.append(
            {
                "message": message,
                "una": receiver.RCV_UNA,
                "nxt": receiver.RCV_NXT,
                "ack": receiver.RCV_ACK,
                "end": receiver.RCV_END,
                "rto_ns": receiver.rto_ns,
                "srtt_ns": receiver.srtt_ns,
                "eaq": [
                    (request.SEQ, request.TS, request.RTX, request.OOO)
                    for request in receiver.eaq.values()
                ],
            }
        )

    def deliver(self, seq, attempt=None, timestamp=None, payload=None):
        receiver = self.receiver
        request = receiver.eaq.get(seq)
        if attempt is None:
            self.assert_request(request)
            attempt = request.attempt
        if timestamp is None:
            timestamp = (request.TS & 0xFFFFFFFF) if request is not None else 0
        if payload is None:
            size = min(CHUNK_SIZE, receiver.file_size - seq * CHUNK_SIZE)
            payload = bytes([seq % 256]) * size
        receiver.receive(
            encode_packet(DATA, seq, attempt, payload, timestamp=timestamp)
        )

    @staticmethod
    def assert_request(request):
        if request is None:
            raise AssertionError("expected an outstanding EAQ request")


class ReceiverStateTests(unittest.TestCase):
    def test_initial_table1_state_and_on_wire_fields(self):
        harness = ReceiverHarness(5000)  # five chunks, window of four
        receiver = harness.receiver

        receiver.start()
        self.assertEqual(receiver.RCV_NXT, 4)
        self.assertEqual(receiver.RCV_UNA, 0)
        self.assertEqual(receiver.RCV_END, 3)
        self.assertIsNone(receiver.RCV_ACK)
        self.assertEqual(receiver.rto_ns, RTO_NS)
        self.assertIsNone(receiver.srtt_ns)
        self.assertEqual(
            [(request.SEQ, request.TS, request.RTX, request.OOO)
             for request in receiver.eaq.values()],
            [(seq, 0, False, 0) for seq in range(4)],
        )

        self.assertEqual(len(harness.sent), 4)
        for index, packet in enumerate(harness.sent):
            self.assertEqual(
                packet, (SNACK, index, 1, b"", 0, ACK_NONE)
            )
            # NXT advances before the send becomes visible.
            self.assertEqual(harness.send_states[index]["nxt"], index + 1)
            self.assertEqual(harness.send_states[index]["una"], 0)
            self.assertEqual(harness.send_states[index]["end"], index)

        # Advance time so the first response yields a matching RTT sample.
        harness.now = 10_000_000
        harness.deliver(0)
        self.assertEqual(receiver.RCV_ACK, 1023)  # inclusive byte index
        self.assertEqual(receiver.RCV_NXT, 5)
        self.assertEqual(receiver.RCV_UNA, 1)
        self.assertEqual(receiver.RCV_END, 4)
        self.assertEqual(receiver.srtt_ns, 10_000_000)
        self.assertEqual(receiver.rto_ns, RTO_NS)

        last = harness.sent[-1]
        self.assertEqual(last, (SNACK, 4, 1, b"", 10_000_000, 1023))
        deliver_snapshot = next(
            snapshot
            for snapshot in harness.snapshots
            if snapshot["message"] == "deliver seq=0"
        )
        self.assertEqual(deliver_snapshot["ack"], 1023)
        self.assertNotIn(1023, deliver_snapshot["eaq"])

    def test_gap_sets_rtx_and_retry_reinserts_at_tail_with_reset_ooo(self):
        harness = ReceiverHarness(5000)  # five chunks
        receiver = harness.receiver
        receiver.start()

        harness.now = 1_000_000
        harness.deliver(1)
        harness.now = 2_000_000
        harness.deliver(2)
        harness.now = 3_000_000
        harness.deliver(3)

        self.assertEqual(receiver.order_retries, 1)
        self.assertEqual(list(receiver.eaq.keys()), [4, 0])
        self.assertEqual(receiver.RCV_NXT, 5)
        self.assertEqual(receiver.RCV_UNA, 4)
        self.assertEqual(receiver.RCV_END, 0)
        self.assertIsNone(receiver.RCV_ACK)
        entry = receiver.eaq[0]
        self.assertEqual((entry.SEQ, entry.TS, entry.RTX, entry.OOO),
                         (0, 3_000_000, False, 0))
        self.assertEqual(entry.attempt, 2)
        self.assertEqual(
            harness.sent[-1], (SNACK, 0, 2, b"", 3_000_000, ACK_NONE)
        )

        gap_snapshot = next(
            snapshot
            for snapshot in harness.snapshots
            if snapshot["message"].startswith("EAQ gap seq=0")
        )
        self.assertEqual(gap_snapshot["eaq"][0][0], 0)
        self.assertTrue(gap_snapshot["eaq"][0][2])  # SNACK.RTX true
        self.assertEqual(gap_snapshot["eaq"][0][3], 3)  # SNACK.OOO count

        retry_snapshot = next(
            snapshot
            for snapshot in harness.snapshots
            if snapshot["message"] == "retry order seq=0 attempt=2"
        )
        self.assertEqual(retry_snapshot["eaq"][-1],
                         (0, 3_000_000, False, 0))
        self.assertEqual(retry_snapshot["eaq"][0][0], 4)
        self.assertEqual(retry_snapshot["una"], 4)
        self.assertEqual(retry_snapshot["end"], 0)

    def test_rtt_samples_require_matching_timestamp_and_attempt(self):
        harness = ReceiverHarness(2048)  # two chunks
        receiver = harness.receiver
        receiver.start()

        harness.now = 10_000_000
        harness.deliver(0, timestamp=123)  # same attempt, wrong timestamp
        self.assertIsNone(receiver.srtt_ns)
        self.assertEqual(receiver.rto_ns, RTO_NS)
        self.assertTrue(any("timestamp mismatch" in message
                            for message in harness.logs))

        harness.now = 200_000_000
        harness.deliver(1, timestamp=0)  # matches request sent at t=0
        self.assertAlmostEqual(receiver.srtt_ms, 200.0, places=6)
        self.assertAlmostEqual(receiver.rto_ms, 600.0, places=6)
        self.assertEqual(receiver.delivered,
                         bytes([0]) * 1024 + bytes([1]) * 1024)

    def test_older_attempt_never_samples_and_backoff_resets_on_match(self):
        # Older attempt after a timeout provides no RTT sample and keeps backoff.
        older = ReceiverHarness(1024)
        receiver = older.receiver
        receiver.start()
        receiver.timeout()
        self.assertEqual(receiver.rto_ns, 2 * RTO_NS)
        self.assertEqual(older.sent[-1], (SNACK, 0, 2, b"", 0, ACK_NONE))
        older.now = 10_000_000
        older.deliver(0, attempt=1, timestamp=0)
        self.assertIsNone(receiver.srtt_ns)
        self.assertEqual(receiver.rto_ns, 2 * RTO_NS)
        self.assertTrue(any("older attempt" in message
                            for message in older.logs))
        self.assertEqual(receiver.completed_ns, 10_000_000)

        # A matching sample recomputes RTO and clears the timeout backoff.
        reset = ReceiverHarness(2048)
        receiver = reset.receiver
        receiver.start()
        reset.now = 0
        reset.deliver(0)
        self.assertEqual(receiver.rto_ns, RTO_NS)
        receiver.timeout()
        self.assertEqual(receiver.rto_ns, 2 * RTO_NS)
        reset.now = 10_000_000
        reset.deliver(1, attempt=2, timestamp=0)
        self.assertEqual(receiver.rto_ns, RTO_NS)
        self.assertEqual(receiver.completed_ns, 10_000_000)

    def test_queue_head_timer_and_timeout_backoff(self):
        harness = ReceiverHarness(4096)  # four chunks
        receiver = harness.receiver
        receiver.start()
        self.assertEqual(harness.timers, [RTO_NS])

        # A non-head response does not restart the queue-head timer.
        harness.deliver(1)
        self.assertEqual(list(receiver.eaq.keys()), [0, 2, 3])
        self.assertEqual(len(harness.timers), 1)
        self.assertEqual(receiver.RCV_UNA, 0)

        # Removing the head starts a fresh timer for the new head.
        harness.deliver(0)
        self.assertEqual(list(receiver.eaq.keys()), [2, 3])
        self.assertEqual(len(harness.timers), 2)
        self.assertEqual(harness.timers[-1], RTO_NS)

        receiver.timeout()
        self.assertEqual(receiver.rto_ns, 2 * RTO_NS)
        self.assertEqual(harness.timers[-1], 2 * RTO_NS)
        self.assertEqual(list(receiver.eaq.keys()), [3, 2])
        self.assertEqual(receiver.timeout_retries, 1)


class WireLoopbackTests(unittest.TestCase):
    def test_ack_and_echoed_timestamp_reclaim_sender_chunks(self):
        data = b"".join(bytes([index]) * CHUNK_SIZE for index in range(6))
        chunks = [data[i:i + CHUNK_SIZE]
                  for i in range(0, len(data), CHUNK_SIZE)]
        clock_ns = [0]
        receiver_packets = []
        sender_packets = []

        sender = Sender(
            chunks,
            lambda *args: None,
            wire_send=lambda kind, seq, attempt, payload=b"", timestamp=0,
            cumulative_ack=ACK_NONE: sender_packets.append(
                (kind, seq, attempt, payload, timestamp, cumulative_ack)
            ),
        )
        receiver = Receiver(
            len(data),
            lambda *args: None,
            lambda: clock_ns[0],
            lambda delay: None,
            lambda message: None,
            wire_send=lambda kind, seq, attempt, payload=b"", timestamp=0,
            cumulative_ack=ACK_NONE: receiver_packets.append(
                (kind, seq, attempt, payload, timestamp, cumulative_ack)
            ),
        )

        receiver.start()
        rx_index = tx_index = 0
        for _ in range(100):
            if receiver.completed_ns is not None or receiver.failure:
                break
            progressed = False
            while rx_index < len(receiver_packets):
                kind, seq, attempt, payload, timestamp, ack = (
                    receiver_packets[rx_index]
                )
                rx_index += 1
                sender.receive(
                    encode_packet(kind, seq, attempt, payload,
                                  timestamp=timestamp, cumulative_ack=ack)
                )
                progressed = True
            while tx_index < len(sender_packets):
                kind, seq, attempt, payload, timestamp, _ack = (
                    sender_packets[tx_index]
                )
                tx_index += 1
                clock_ns[0] += 1_000_000
                receiver.receive(
                    encode_packet(kind, seq, attempt, payload,
                                  timestamp=timestamp)
                )
                progressed = True
            if not progressed:
                break

        self.assertIsNone(receiver.failure)
        self.assertIsNotNone(receiver.completed_ns)
        self.assertEqual(receiver.delivered, data)
        self.assertEqual(sender.freed, 2)
        self.assertEqual(sender.retained, 4)
        self.assertEqual(sender.teardown(), 4)
        self.assertEqual(sender.freed, 2)

        snacks = [packet for packet in receiver_packets
                  if packet[0] == SNACK]
        self.assertEqual(len(snacks), 6)  # no standalone final ACK SNACK
        self.assertEqual(snacks[0][5], ACK_NONE)
        snack_by_seq = {packet[1]: packet for packet in snacks}
        self.assertEqual(snack_by_seq[4][5], 1023)
        self.assertEqual(snack_by_seq[5][5], 2047)

        data_by_seq = {packet[1]: packet for packet in sender_packets
                       if packet[0] == DATA}
        self.assertEqual(data_by_seq[4][4], snack_by_seq[4][4])
        self.assertEqual(data_by_seq[5][4], snack_by_seq[5][4])


if __name__ == "__main__":
    unittest.main()
