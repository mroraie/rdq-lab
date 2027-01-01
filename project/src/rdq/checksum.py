"""CRC32 helpers for RDQ packet integrity."""

from struct import Struct
import zlib


CHECKSUM = Struct("!I")  # CRC32 of the header fields and payload.
CHECKSUM_SIZE = CHECKSUM.size


def compute_checksum(header, payload):
    return zlib.crc32(header + payload) & 0xFFFFFFFF


def pack_checksum(header, payload):
    return CHECKSUM.pack(compute_checksum(header, payload))


def unpack_checksum(datagram, offset):
    return CHECKSUM.unpack_from(datagram, offset)[0]


def verify_checksum(header, payload, expected):
    return compute_checksum(header, payload) == expected
