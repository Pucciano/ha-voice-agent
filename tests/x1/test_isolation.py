"""Phase A0 tooling: the pf anchor rules and the check script's verdicts.

Nothing here loads pf rules, runs tcpdump or touches the robot. The rules are
parsed with `pfctl -n` (no root needed) where pfctl exists.
"""

import pathlib
import re
import shutil
import struct
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
RULES = ROOT / "scripts/x1/mac/pf.x1-isolation.conf"
CHECK = ROOT / "scripts/x1_isolation_check.sh"
PF = ROOT / "scripts/x1_isolation_pf.sh"


def filter_rules():
    """pass/block rules with continuation lines joined, comments dropped."""

    text = RULES.read_text().replace("\\\n", " ")
    rules = []
    for line in text.splitlines():
        line = " ".join(line.split("#", 1)[0].split())
        if line.startswith(("pass", "block")):
            rules.append(line)
    return rules


def test_rules_contain_no_literal_host_or_network_addresses():
    body = "\n".join(filter_rules())
    ipv4 = set(re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", body))
    assert ipv4 <= {"255.255.255.255"}  # only the DHCP limited broadcast
    ipv6 = set(re.findall(r"\b[0-9a-f]{1,4}:[0-9a-f:]*:[0-9a-f/]*", body))
    # Only link-local scope and well-known multicast groups, no ULA/global.
    assert all(a.startswith(("fe80", "ff02")) for a in ipv6), ipv6


def test_every_rule_is_quick_and_the_block_comes_last():
    rules = filter_rules()
    assert rules, "no rules parsed"
    assert all(" quick " in f" {r} " for r in rules)
    assert rules[-1] == "block drop in log quick on $lan_if all"
    assert all(r.startswith("pass in quick on $lan_if") for r in rules[:-1])


def test_no_negated_self_or_egress_rule():
    rules = filter_rules()
    assert not any("! self" in r for r in rules)
    assert not any(r.startswith(("pass out", "block drop out")) for r in rules)


def test_only_dhcpv4_and_neighbour_discovery_are_passed():
    passes = [r for r in filter_rules() if r.startswith("pass")]
    for rule in passes:
        dhcp = (
            "inet proto udp" in rule and "port 68" in rule and "port 67" in rule
        )
        nd = "inet6 proto icmp6" in rule and re.search(
            r"icmp6-type (routersol|\{ neighbrsol, neighbradv \})", rule
        )
        assert dhcp or nd, rule
        assert "no state" in rule


@pytest.mark.skipif(not shutil.which("pfctl"), reason="pfctl not available")
def test_pfctl_parses_the_anchor_and_keeps_the_block_last():
    done = subprocess.run(
        ["pfctl", "-a", "com.apple/100.x1-isolation", "-vnf", str(RULES)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    parsed = [
        line
        for line in done.stdout.splitlines()
        if line.startswith(("pass", "block"))
    ]
    assert parsed[-1] == "block drop in log quick on bridge100 all"
    assert sum(line.startswith("block") for line in parsed) == 1
    # Dynamic interface addresses survive the parse (no load-time expansion).
    assert any("(bridge100)" in line for line in parsed)


def _verdict(*args):
    src = CHECK.read_text()
    body = "\n".join(
        (
            re.search(
                rf"^{name}\(\) \{{.*?^\}}", src, re.DOTALL | re.MULTILINE
            ).group(0)
            if name == "verdict"
            else re.search(rf"^{name}\(\).*$", src, re.MULTILINE).group(0)
        )
        for name in ("is_count", "verdict")
    )
    done = subprocess.run(
        ["bash", "-c", f'{body}\nverdict "$@"', "verdict", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


@pytest.mark.parametrize(
    "control,sent,egress,replies,expected",
    [
        ("ok", "3", "0", "0", "BLOCKED"),
        ("ok", "3", "1", "0", "LEAK"),  # marker seen leaving the Mac
        ("ok", "3", "0", "2", "LEAK"),  # robot got replies
        (
            "ok",
            "0",
            "0",
            "0",
            "NOT EVALUABLE (no marked packet left the robot)",
        ),
        (
            "failed",
            "3",
            "0",
            "0",
            "NOT EVALUABLE (target unreachable from the Mac)",
        ),
        ("none", "0", "0", "0", "NOT RUN (no target)"),
    ],
)
def test_verdict_never_reports_blocked_without_proof(
    control, sent, egress, replies, expected
):
    assert _verdict(control, sent, egress, replies) == expected


def _run(script, *args, env_extra=None, tmp_path):
    env = {
        "HOME": str(tmp_path),
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "X1_ENV": str(tmp_path / "absent.env"),
        **(env_extra or {}),
    }
    # A fake sudo first on PATH proves no privileged step is reached.
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    sudo = bindir / "sudo"
    sudo.write_text("#!/bin/sh\necho SUDO-CALLED >&2\nexit 99\n")
    sudo.chmod(0o755)
    env["PATH"] = f"{bindir}:{env['PATH']}"
    return subprocess.run(
        ["bash", str(script), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_check_script_needs_a_robot_address(tmp_path):
    done = _run(CHECK, tmp_path=tmp_path)
    assert done.returncode == 2
    assert "no robot address" in done.stderr
    assert "SUDO-CALLED" not in done.stderr


def test_check_script_refuses_to_write_evidence_into_the_repo(tmp_path):
    done = _run(
        CHECK,
        str(ROOT / "evidence"),
        env_extra={"X1_SSH_HOST": "192.0.2.2"},
        tmp_path=tmp_path,
    )
    assert done.returncode == 2
    assert "refusing to write evidence into the repository" in done.stderr
    assert "SUDO-CALLED" not in done.stderr
    assert not (ROOT / "evidence").exists()


def test_pf_helper_rejects_unknown_commands(tmp_path):
    done = _run(PF, "flush-everything", tmp_path=tmp_path)
    assert done.returncode == 2
    assert "SUDO-CALLED" not in done.stderr


@pytest.mark.skipif(not shutil.which("pfctl"), reason="pfctl not available")
def test_pf_helper_check_parses_without_sudo(tmp_path):
    done = _run(PF, "check", tmp_path=tmp_path)
    assert done.returncode == 0, done.stderr
    assert "SUDO-CALLED" not in done.stderr
    assert "block drop in log quick on bridge100 all" in done.stdout


def _pcap(*frames):
    """A minimal Ethernet pcap file with the given IPv4/IPv6 packets."""

    out = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
    for i, ip in enumerate(frames):
        ethertype = b"\x86\xdd" if ip[0] >> 4 == 6 else b"\x08\x00"
        eth = b"\x02" * 6 + b"\x04" * 6 + ethertype + ip
        out += struct.pack("<IIII", 1_700_000_000 + i, 0, len(eth), len(eth))
        out += eth
    return out


def _ipv4(proto, payload, src="192.0.2.2", dst="198.51.100.1"):
    header = struct.pack(
        "!BBHHHBBH4s4s",
        0x45,
        0,
        20 + len(payload),
        1,
        0,
        64,
        proto,
        0,
        bytes(map(int, src.split("."))),
        bytes(map(int, dst.split("."))),
    )
    return header + payload


def _dns_query(name):
    qname = b"".join(
        bytes([len(label)]) + label.encode() for label in name.split(".")
    )
    body = struct.pack("!HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0)
    body += qname + b"\0" + struct.pack("!HH", 1, 1)
    return struct.pack("!HHHH", 40000, 53, 8 + len(body), 0) + body


def _marked(pcap_path, read_filter, mark):
    src = CHECK.read_text()
    body = re.search(r"^marked\(\) \{.*?^\}", src, re.DOTALL | re.MULTILINE)
    done = subprocess.run(
        [
            "bash",
            "-c",
            f'{body.group(0)}\nmarked "$1" "$2"',
            "m",
            str(pcap_path),
            read_filter,
        ],
        env={"MARK": mark, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
        capture_output=True,
        text=True,
        check=True,
    )
    return int(done.stdout.strip())


@pytest.mark.skipif(not shutil.which("tcpdump"), reason="tcpdump not available")
def test_marked_counts_packets_not_lines(tmp_path):
    mark = "x1-a0-0123456789ab"
    echo = struct.pack("!BBHHH", 8, 0, 0, 1, 0) + mark.encode()
    pcap = tmp_path / "t.pcap"
    pcap.write_bytes(
        _pcap(
            # DNS: the marker is printed in the header line AND the payload.
            _ipv4(17, _dns_query(f"{mark}.example.com")),
            _ipv4(17, _dns_query(f"{mark}.example.com")),
            _ipv4(1, echo),  # ICMP echo carrying the marker
            _ipv4(17, _dns_query("unrelated.example.com")),
        )
    )
    assert _marked(pcap, "port 53", mark) == 2
    assert _marked(pcap, "icmp", mark) == 1
    assert _marked(pcap, "icmp or port 53", mark) == 3


# ---- --evaluate: fail closed on missing, failed or unreadable captures ----

ROBOT4, MAC4 = "192.0.2.2", "192.0.2.1"
ROBOT6 = "2001:db8:2::2"
MAC6 = "2001:db8:2::1"
MARK = "x1-a0-feedfacecafe"
EGRESS = ("egress_en8", "egress_lo0")


def _ipv6(next_header, payload, src=ROBOT6, dst="2001:db8:9::1"):
    import ipaddress

    header = struct.pack("!IHBB", 6 << 28, len(payload), next_header, 64)
    header += ipaddress.IPv6Address(src).packed
    header += ipaddress.IPv6Address(dst).packed
    return header + payload


def _echo(icmp_type):
    return struct.pack("!BBHHH", icmp_type, 0, 0, 7, 0) + MARK.encode()


def _evidence(tmp_path, egress_frames=(), **meta_overrides):
    out = tmp_path / "evidence"
    out.mkdir()
    lan = [_ipv4(1, _echo(8), src=ROBOT4) for _ in range(3)]
    lan += [_ipv6(58, _echo(128)) for _ in range(3)]
    lan += [_ipv4(17, _dns_query(f"{MARK}.example.com"), src=ROBOT4)] * 2
    (out / "lan.pcap").write_bytes(_pcap(*lan))
    for name in EGRESS:
        frames = egress_frames if name == "egress_en8" else ()
        (out / f"{name}.pcap").write_bytes(_pcap(*frames))
    for name in ("lan", *EGRESS):
        (out / f"tcpdump_{name}.err").write_text(
            f"tcpdump: listening on {name}, link-type EN10MB\n"
            "0 packets captured\n0 packets received by filter\n"
            "0 packets dropped by kernel\n"
        )
    (out / "probe.txt").write_text(
        "v4 target=192.0.2.254 sent=3 replies=0 errors=3\n"
        "v6 target=2001:db8:9::1 sent=3 replies=0 errors=1\n"
    )
    (out / "dns.txt").write_text(
        f"Server:    {MAC4}\nAddress 1: {MAC4}\n\n"
        f"nslookup: can't resolve '{MARK}.example.com'\n"
    )
    meta = {
        "MARK": MARK,
        "DNS_NAME": f"{MARK}.example.com",
        "HOST": ROBOT4,
        "LAN4": MAC4,
        "NET4": "192.0.2.0/24",
        "NET6": "2001:db8:2::/64",
        "NOT_MAC6": f" and not src host {MAC6}",
        "C4": "ok",
        "C6": "ok",
        "CP4": "none",
        "CP6": "none",
        "TEST_V4": "192.0.2.254",
        "TEST_V6": "2001:db8:9::1",
        "PUB_V4": "",
        "PUB_V6": "",
        "CAPTURE_START_FAILED": "",
        "CAPTURES": " ".join(("lan", *EGRESS)),
        **meta_overrides,
    }
    (out / "meta.env").write_text(
        "".join(f"{k}={v}\n" for k, v in meta.items())
    )
    return out


def _evaluate(out):
    return subprocess.run(
        ["bash", str(CHECK), "--evaluate", str(out)],
        env={
            "HOME": str(out.parent),
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "X1_ENV": str(out.parent / "absent.env"),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def _verdicts(stdout):
    return {
        line.split()[0]: line.split("-> ", 1)[1]
        for line in stdout.splitlines()
        if "-> " in line
    }


needs_tcpdump = pytest.mark.skipif(
    not shutil.which("tcpdump"), reason="tcpdump not available"
)


@needs_tcpdump
def test_evaluate_healthy_evidence_is_blocked(tmp_path):
    done = _evaluate(_evidence(tmp_path))
    assert done.returncode == 0, done.stdout + done.stderr
    assert _verdicts(done.stdout) == {
        "ipv4": "BLOCKED",
        "ipv6": "BLOCKED",
        "dns": "BLOCKED",
        "passive": "BLOCKED",
    }
    assert "capture sanity, 2 evaluated" in done.stdout
    assert "robot-sent=3" in done.stdout  # v6: the Mac's address excluded
    assert "robot-sent=2" in done.stdout  # dns: packets, not lines


@needs_tcpdump
def test_evaluate_missing_egress_capture_is_not_evaluable(tmp_path):
    out = _evidence(tmp_path)
    (out / "egress_lo0.pcap").unlink()
    done = _evaluate(out)
    assert done.returncode == 1
    assert set(_verdicts(done.stdout).values()) == {
        "NOT EVALUABLE (capture missing, failed or unreadable)"
    }
    assert "egress_lo0" in done.stdout


@needs_tcpdump
def test_evaluate_corrupt_capture_is_not_evaluable(tmp_path):
    out = _evidence(tmp_path)
    (out / "egress_en8.pcap").write_bytes(b"not a pcap file at all" * 4)
    done = _evaluate(out)
    assert done.returncode == 1
    assert "BLOCKED" not in done.stdout


@needs_tcpdump
def test_evaluate_capture_that_never_started_is_not_evaluable(tmp_path):
    out = _evidence(tmp_path, CAPTURE_START_FAILED=" egress_lo0")
    done = _evaluate(out)
    assert done.returncode == 1
    assert "BLOCKED" not in done.stdout


@needs_tcpdump
def test_evaluate_tcpdump_error_in_log_is_not_evaluable(tmp_path):
    out = _evidence(tmp_path)
    log = out / "tcpdump_egress_en8.err"
    log.write_text(log.read_text() + "tcpdump: pcap_loop: device went away\n")
    done = _evaluate(out)
    assert done.returncode == 1
    assert "BLOCKED" not in done.stdout


@needs_tcpdump
def test_evaluate_missing_probe_output_is_not_evaluable(tmp_path):
    out = _evidence(tmp_path)
    (out / "probe.txt").unlink()
    done = _evaluate(out)
    verdicts = _verdicts(done.stdout)
    assert done.returncode == 1
    assert verdicts["ipv4"].startswith("NOT EVALUABLE")
    assert verdicts["ipv6"].startswith("NOT EVALUABLE")


@needs_tcpdump
def test_evaluate_marked_packet_on_egress_is_a_leak(tmp_path):
    leaked = _ipv4(1, _echo(8), src="198.51.100.7")  # after NAT: new source
    done = _evaluate(_evidence(tmp_path, egress_frames=(leaked,)))
    assert done.returncode == 1
    assert _verdicts(done.stdout)["ipv4"] == "LEAK"


@needs_tcpdump
def test_evaluate_reads_meta_as_data_never_as_code(tmp_path):
    canary = tmp_path / "pwned"
    out = _evidence(tmp_path)
    with (out / "meta.env").open("a") as meta:
        meta.write(f"PATH=/nonexistent\nEVIL=$(touch {canary})\n")
        meta.write(f"HOST=$(touch {canary})\n")
    _evaluate(out)
    assert not canary.exists()


@pytest.mark.parametrize(
    "control,sent,egress,replies,capture,expected",
    [
        (
            "ok",
            "3",
            "0",
            "0",
            "failed",
            "NOT EVALUABLE (capture missing, failed or unreadable)",
        ),
        (
            "ok",
            "unreadable",
            "0",
            "0",
            "ok",
            "NOT EVALUABLE (capture or probe output unreadable)",
        ),
        (
            "ok",
            "3",
            "unreadable",
            "0",
            "ok",
            "NOT EVALUABLE (capture or probe output unreadable)",
        ),
        (
            "ok",
            "3",
            "0",
            "?",
            "ok",
            "NOT EVALUABLE (capture or probe output unreadable)",
        ),
    ],
)
def test_verdict_fails_closed(
    control, sent, egress, replies, capture, expected
):
    assert _verdict(control, sent, egress, replies, capture) == expected


@needs_tcpdump
def test_evaluate_refuses_a_capture_list_without_egress(tmp_path):
    # The run once handed the evaluation only the bridge capture.
    done = _evaluate(_evidence(tmp_path, CAPTURES="lan"))
    assert done.returncode == 1
    assert "<no egress captures>" in done.stdout
    assert "BLOCKED" not in done.stdout
