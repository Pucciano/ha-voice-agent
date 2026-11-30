"""Parse the Deebot X1 OMNI OTA container and list its sections.

The stock OTA packages (see docs/x1_omni_firmware.md) are not bare images:
each is a flat sequence of records

    01 01 | id (2 bytes) | length (4 bytes, little-endian)
          | payload (length bytes) | sha256 trailer (64 ASCII-hex bytes)

placed back to back with no outer header, ending exactly at EOF. The record
payloads are encrypted (entropy ~8, every length a multiple of the 16-byte
AES block size), so this tool reports the layout and integrity structure but
does not decrypt. The SHA-256 trailer is over the decrypted payload, so it
does not match the ciphertext and is reported, not checked, here.

Offline only; operates on the files fetched by x1_firmware_fetch.py.

    python3 -I scripts/x1_firmware_inspect.py FILE.bin [FILE.bin ...]
"""

import argparse
import math
import pathlib
import struct
import sys
from collections import Counter

MAGIC = b"\x01\x01"
HEADER_LEN = 8  # magic(2) + id(2) + length(4)
TRAILER_LEN = 64  # SHA-256 as ASCII hex
BLOCK = 16  # AES block size


def shannon(data):
    if not data:
        return 0.0
    counts = Counter(data)
    n = len(data)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def parse(data):
    """Yield (offset, record_id, length, payload, trailer) for each record.

    Raise ValueError if the records do not tile the file exactly.
    """

    offset = 0
    while offset < len(data):
        if data[offset : offset + 2] != MAGIC:
            raise ValueError(f"no 0101 record magic at offset {offset:#x}")
        record_id = data[offset + 2 : offset + 4]
        (length,) = struct.unpack("<I", data[offset + 4 : offset + HEADER_LEN])
        start = offset + HEADER_LEN
        end = start + length
        trailer = data[end : end + TRAILER_LEN]
        if end + TRAILER_LEN > len(data):
            raise ValueError(f"record at {offset:#x} runs past EOF")
        yield offset, record_id.hex(), length, data[start:end], trailer
        offset = end + TRAILER_LEN
    if offset != len(data):
        raise ValueError("records do not reach EOF")


def inspect(path, sample=1 << 16, log=print):
    data = path.read_bytes()
    records = list(parse(data))
    log(f"{path.name}: {len(records)} records, {len(data):,} bytes")
    log(f"  {'offset':>12}  {'id':>4}  {'length':>12}  {'H':>5}  aligned")
    for offset, record_id, length, payload, _trailer in records:
        entropy = shannon(payload[:sample])
        aligned = "yes" if length % BLOCK == 0 else "NO"
        log(
            f"  {offset:>#12x}  {record_id:>4}  {length:>12,}"
            f"  {entropy:>5.2f}  {aligned}"
        )
    return records


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="+", type=pathlib.Path)
    args = parser.parse_args(argv)
    status = 0
    for path in args.files:
        try:
            inspect(path)
        except (OSError, ValueError) as error:
            print(f"{path}: {error}", file=sys.stderr)
            status = 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
