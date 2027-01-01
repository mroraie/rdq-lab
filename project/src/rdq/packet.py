"""Packet encoding and decoding for the RDQ wire header."""

from struct import Struct

from .checksum import CHECKSUM, pack_checksum, unpack_checksum, verify_checksum
from .constants import ACK_NONE


# Type, chunk sequence number, request attempt, SNACK timestamp, cumulative ACK.
HEADER = Struct("!BIIII")
HEADER_SIZE = HEADER.size + CHECKSUM.size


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
    return header + pack_checksum(header, payload) + payload


def decode_packet_full(datagram):
    datagram = bytes(datagram)
    if len(datagram) < HEADER_SIZE:
        return None
    header = datagram[:HEADER.size]
    checksum = unpack_checksum(datagram, HEADER.size)
    payload = datagram[HEADER_SIZE:]
    if not verify_checksum(header, payload, checksum):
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
