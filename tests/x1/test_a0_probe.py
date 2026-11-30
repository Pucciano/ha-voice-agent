"""The A0 probe's packet helpers (the sending itself only runs on the X1)."""

import pathlib
import struct
import sys

import pytest

sys.path.insert(
    0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts/x1/device")
)
import a0_probe as probe  # path set up just above

TAG = probe.marker("0123abcd")


def test_marker_is_ascii_and_unique_per_nonce():
    assert TAG == b"x1-a0-0123abcd"
    assert probe.marker("other") != TAG


def test_inet_checksum_known_vector():
    # RFC 1071 example words 0001 f203 f4f5 f6f7 -> checksum 0x220d
    assert probe.inet_checksum(bytes.fromhex("0001f203f4f5f6f7")) == 0x220D


def test_inet_checksum_pads_odd_length():
    assert probe.inet_checksum(b"\x01") == probe.inet_checksum(b"\x01\x00")


def test_ipv4_echo_request_verifies_to_zero():
    packet = probe.echo_request(probe.ICMP_ECHO, 0x1234, 7, TAG, True)
    assert packet[0] == probe.ICMP_ECHO
    assert struct.unpack("!HH", packet[4:8]) == (0x1234, 7)
    assert packet.endswith(TAG)
    # A correct checksum makes the whole message sum to zero.
    assert probe.inet_checksum(packet) == 0


def test_ipv6_echo_request_leaves_checksum_to_kernel():
    packet = probe.echo_request(probe.ICMP6_ECHO, 1, 0, TAG, False)
    assert packet[0] == probe.ICMP6_ECHO
    assert packet[2:4] == b"\0\0"
    assert packet.endswith(TAG)


def _icmp(icmp_type, ident, payload):
    return struct.pack("!BBHHH", icmp_type, 0, 0, ident, 0) + payload


def _v4_error(quoted_ident, quoted_type=probe.ICMP_ECHO):
    # Outer ICMP error header + quoted IPv4 header (IHL 5) + ONLY 8 bytes of
    # the original ICMP message, as RFC 792 hosts commonly send: no marker.
    inner_ip = bytes([0x45]) + bytes(19)
    quoted = struct.pack("!BBHHH", quoted_type, 0, 0, quoted_ident, 0)
    return struct.pack("!BBHI", probe.ICMP_UNREACH, 1, 0, 0) + inner_ip + quoted


def _v6_error(quoted_ident):
    inner_ip = bytes(40)
    quoted = _icmp(probe.ICMP6_ECHO, quoted_ident, TAG)
    return (
        struct.pack("!BBHI", probe.ICMP6_UNREACH, 0, 0, 0) + inner_ip + quoted
    )


@pytest.mark.parametrize(
    "message,family,expected",
    [
        (_icmp(probe.ICMP_ECHOREPLY, 42, TAG), "v4", "reply"),
        (_icmp(probe.ICMP_ECHOREPLY, 43, TAG), "v4", None),  # other ping
        (_icmp(probe.ICMP_ECHOREPLY, 42, b"other"), "v4", None),  # no marker
        (_v4_error(42), "v4", "error"),  # 8-byte quote, marker absent
        (_v4_error(43), "v4", None),  # quotes someone else's request
        (_v4_error(42, quoted_type=probe.ICMP_ECHOREPLY), "v4", None),
        (_icmp(probe.ICMP6_ECHOREPLY, 42, TAG), "v6", "reply"),
        (_v6_error(42), "v6", "error"),
        (_v6_error(7), "v6", None),
        (_icmp(135, 42, TAG), "v6", None),  # neighbour solicitation
        (b"\x00\x00", "v4", None),  # truncated
    ],
)
def test_classify_matches_only_our_packets(message, family, expected):
    assert probe.classify(message, family, 42, TAG) == expected


def test_strip_ipv4_header_uses_ihl():
    header = bytes([0x46]) + bytes(23)  # IHL 6 -> 24 bytes with options
    assert probe._strip_ipv4_header(header + b"ICMP") == b"ICMP"


def test_sockaddr_in6_layout_matches_linux():
    addr = bytes(range(16))
    raw = probe.sockaddr_in6(addr)
    assert len(raw) == 28
    family, port, flowinfo = struct.unpack("=HHI", raw[:8])
    assert (family, port, flowinfo) == (10, 0, 0)
    assert raw[8:24] == addr
