"""x1_firmware_inspect.py: OTA container parsing on synthetic records.

No vendor firmware: the tests build the 01 01 record layout by hand.
"""

import hashlib
import struct

import pytest

import x1_firmware_inspect as insp


def record(record_id, payload):
    trailer = hashlib.sha256(payload).hexdigest().encode()  # ascii hex, 64 B
    return insp.MAGIC + record_id + struct.pack("<I", len(payload)) + payload + trailer


def test_parse_walks_every_record_to_eof():
    blob = record(b"\x14\x33", b"\x00" * 32) + record(b"\xa5\x3d", b"\xff" * 48)
    records = list(insp.parse(blob))
    assert [(r[1], r[2]) for r in records] == [("1433", 32), ("a53d", 48)]
    assert records[0][0] == 0
    assert records[1][0] == insp.HEADER_LEN + 32 + insp.TRAILER_LEN


def test_trailer_is_the_ascii_hex_sha256_of_the_payload():
    payload = b"section" * 9
    (_, _, _, got_payload, trailer), = insp.parse(record(b"\x05\x33", payload))
    assert got_payload == payload
    assert trailer.decode() == hashlib.sha256(payload).hexdigest()


def test_bad_magic_is_rejected():
    with pytest.raises(ValueError, match="record magic"):
        list(insp.parse(b"\x02\x02\x00\x00\x00\x00\x00\x00"))


def test_length_past_eof_is_rejected():
    truncated = insp.MAGIC + b"\x00\x00" + struct.pack("<I", 999)
    with pytest.raises(ValueError, match="past EOF|reach EOF"):
        list(insp.parse(truncated))


def test_trailing_garbage_is_rejected():
    with pytest.raises(ValueError, match="reach EOF|record magic"):
        list(insp.parse(record(b"\x00\x00", b"x" * 16) + b"tail"))


def test_entropy_is_low_for_constant_and_high_for_random():
    assert insp.shannon(b"\x00" * 4096) == 0.0
    assert insp.shannon(bytes(range(256)) * 16) == pytest.approx(8.0)


def test_inspect_reports_alignment(tmp_path, capsys):
    path = tmp_path / "fake.bin"
    path.write_bytes(record(b"\x14\x33", b"\x00" * 16) + record(b"\x0f\x31", b"y" * 15))
    insp.inspect(path)
    out = capsys.readouterr().out
    assert "2 records" in out
    assert "yes" in out and "NO" in out  # 16-aligned vs not


def test_main_flags_a_broken_file(tmp_path, capsys):
    bad = tmp_path / "bad.bin"
    bad.write_bytes(b"not a container")
    assert insp.main([str(bad)]) == 1
    assert "bad.bin" in capsys.readouterr().err
