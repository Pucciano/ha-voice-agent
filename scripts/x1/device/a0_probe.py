"""A0 controlled reachability probe, executed ON the X1 OMNI from stdin.

Nothing is written to the robot: the Mac pipes this file into the robot's
Python 2.7.14 over SSH (scripts/x1_isolation_check.sh does this):

    python - <nonce> <ipv4 target|-> <ipv6 target|-> < a0_probe.py

For each target it sends a few ICMP echo requests whose payload carries the
unique marker "x1-a0-<nonce>", then reports replies and ICMP errors. The
marker lets the Mac find the very same packets in every capture, including
after NAT has rewritten their source address.

The robot's Python is built without IPv6 support (socket.has_ipv6 is False,
so sendto() rejects AF_INET6 addresses), but the kernel supports IPv6 and
the ctypes module is present. IPv6 therefore uses a raw ICMPv6 socket created
by Python and libc's inet_pton()/sendto() through ctypes; the kernel fills in
the ICMPv6 checksum for raw ICMPv6 sockets (RFC 3542). No extra binary is
needed.

Keep this file Python 2.7 compatible; the pure helpers are unit-tested on the
Mac under Python 3.
"""

# This file runs on the robot's Python 2.7.14: f-strings do not exist there.
# ruff: noqa: UP031

import ctypes
import ctypes.util
import os
import select
import socket
import struct
import sys
import time

AF_INET6 = 10  # Linux value; socket.AF_INET6 may be absent without IPv6
IPPROTO_ICMPV6 = 58
ICMP_ECHO, ICMP_ECHOREPLY, ICMP_UNREACH = 8, 0, 3
ICMP6_ECHO, ICMP6_ECHOREPLY, ICMP6_UNREACH = 128, 129, 1
COUNT = 3
WAIT = 2.0


def marker(nonce):
    """The payload marker the Mac searches for in its captures."""

    return ("x1-a0-%s" % nonce).encode("ascii")


def inet_checksum(data):
    """RFC 1071 one's-complement checksum."""

    if len(data) % 2:
        data += b"\0"
    total = 0
    for i in range(0, len(data), 2):
        total += (bytearray(data)[i] << 8) + bytearray(data)[i + 1]
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF


def echo_request(icmp_type, ident, seq, payload, with_checksum):
    """An ICMP/ICMPv6 echo request; ICMPv6 leaves the checksum to the kernel."""

    header = struct.pack("!BBHHH", icmp_type, 0, 0, ident, seq)
    if not with_checksum:
        return header + payload
    csum = inet_checksum(header + payload)
    return struct.pack("!BBHHH", icmp_type, 0, csum, ident, seq) + payload


def _quoted_echo_ident(message, request_type, ipv6):
    """Identifier of the echo request quoted in an ICMP error, else None.

    An ICMP error quotes the offending packet after its own 8-byte header:
    the original IP header (IPv4: IHL words; IPv6: fixed 40 bytes) and at
    least the first 8 bytes of the original ICMP message. ICMPv4 errors often
    quote ONLY those 8 bytes (RFC 792), so the payload marker is usually NOT
    in an ICMPv4 error; type and identifier of the quoted request are.
    """

    inner = message[8:]
    if not inner:
        return None
    ip_len = 40 if ipv6 else (bytearray(inner)[0] & 0x0F) * 4
    quoted = inner[ip_len : ip_len + 8]
    if len(quoted) < 8 or bytearray(quoted)[0] != request_type:
        return None
    return struct.unpack("!H", quoted[4:6])[0]


def classify(message, family, ident, tag):
    """Return 'reply', 'error' or None for one received ICMP message.

    message starts at the ICMP header; family is "v4" or "v6". An echo reply
    counts only when it carries our identifier and marker; an error
    (destination unreachable) counts when the echo request it quotes carries
    our identifier.
    """

    if family == "v6":
        reply_type, error_type, request_type = (
            ICMP6_ECHOREPLY,
            ICMP6_UNREACH,
            ICMP6_ECHO,
        )
    else:
        reply_type, error_type, request_type = (
            ICMP_ECHOREPLY,
            ICMP_UNREACH,
            ICMP_ECHO,
        )
    if len(message) < 8:
        return None
    icmp_type = bytearray(message)[0]
    if icmp_type == reply_type:
        got_ident = struct.unpack("!H", message[4:6])[0]
        if got_ident == ident and tag in message:
            return "reply"
    elif (
        icmp_type == error_type
        and _quoted_echo_ident(message, request_type, family == "v6") == ident
    ):
        return "error"
    return None


def sockaddr_in6(packed_addr):
    """struct sockaddr_in6 for Linux: family, port, flowinfo, addr, scope."""

    return struct.pack("=HHI16sI", AF_INET6, 0, 0, packed_addr, 0)


def _strip_ipv4_header(packet):
    if not packet:
        return packet
    return packet[(bytearray(packet)[0] & 0x0F) * 4 :]


def _collect(sock, family, ident, tag, strip):
    replies = errors = 0
    deadline = time.time() + WAIT
    while True:
        left = deadline - time.time()
        if left <= 0:
            break
        ready = select.select([sock], [], [], left)[0]
        if not ready:
            break
        data = sock.recv(4096)
        verdict = classify(strip(data) if strip else data, family, ident, tag)
        if verdict == "reply":
            replies += 1
        elif verdict == "error":
            errors += 1
    return replies, errors


def probe_v4(target, tag, ident):
    sock = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
    sent = 0
    for seq in range(COUNT):
        packet = echo_request(ICMP_ECHO, ident, seq, tag, True)
        sock.sendto(packet, (target, 0))
        sent += 1
    replies, errors = _collect(sock, "v4", ident, tag, _strip_ipv4_header)
    sock.close()
    return sent, replies, errors


def probe_v6(target, tag, ident):
    libc = ctypes.CDLL(
        ctypes.util.find_library("c") or "libc.so.6", use_errno=True
    )
    packed = ctypes.create_string_buffer(16)
    if libc.inet_pton(AF_INET6, target.encode("ascii"), packed) != 1:
        raise ValueError("not a numeric IPv6 address: %s" % target)
    sock = socket.socket(AF_INET6, socket.SOCK_RAW, IPPROTO_ICMPV6)
    address = ctypes.create_string_buffer(sockaddr_in6(packed.raw), 28)
    sent = 0
    for seq in range(COUNT):
        packet = echo_request(ICMP6_ECHO, ident, seq, tag, False)
        rc = libc.sendto(sock.fileno(), packet, len(packet), 0, address, 28)
        if rc == len(packet):
            sent += 1
        else:
            err = ctypes.get_errno()
            print("v6 sendto errno=%d (%s)" % (err, os.strerror(err)))
    replies, errors = _collect(sock, "v6", ident, tag, None)
    sock.close()
    return sent, replies, errors


def main(argv):
    nonce, target4, target6 = argv[1], argv[2], argv[3]
    tag = marker(nonce)
    ident = os.getpid() & 0xFFFF
    for family, target, probe in (
        ("v4", target4, probe_v4),
        ("v6", target6, probe_v6),
    ):
        if target == "-":
            print("%s target=- skipped" % family)
            continue
        try:
            sent, replies, errors = probe(target, tag, ident)
            print(
                "%s target=%s sent=%d replies=%d errors=%d"
                % (family, target, sent, replies, errors)
            )
        except Exception as error:  # noqa: BLE001 - report, keep testing
            print("%s target=%s failed: %s" % (family, target, error))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
