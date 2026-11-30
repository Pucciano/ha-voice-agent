"""x1_isolation_check.sh end to end in RUN mode, with simulated commands.

The earlier tests only exercised `--evaluate`, which reads the capture list as
a string; the run kept it as a bash array, and "${CAPTURES:-}" expanded to its
first element only, so the run silently evaluated no egress capture at all.
These tests drive the whole run: fake sudo/ifconfig/route/ndp/ping/pfctl/
netstat/ssh, and a fake tcpdump that writes real pcap files (read back with the
real tcpdump) and keeps running until it is killed, like the real one. No pf
rule, no network interface and no robot is touched.
"""

import os
import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHECK = ROOT / "scripts/x1_isolation_check.sh"
REAL_TCPDUMP = shutil.which("tcpdump") or "/usr/sbin/tcpdump"

pytestmark = pytest.mark.skipif(
    not os.path.exists(REAL_TCPDUMP), reason="tcpdump not available"
)

# Documentation-range addresses only (RFC 5737 / RFC 3849).
MKPCAP = r"""
import ipaddress, os, struct, sys

path, iface, mode = sys.argv[1:4]
fake = os.environ["FAKE_DIR"]
out = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)

def v4(proto, payload, src, dst):
    hdr = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(payload), 1, 0, 64,
                      proto, 0, ipaddress.IPv4Address(src).packed,
                      ipaddress.IPv4Address(dst).packed)
    return b"\x08\x00", hdr + payload

def v6(nh, payload, src, dst):
    hdr = struct.pack("!IHBB", 6 << 28, len(payload), nh, 64)
    hdr += ipaddress.IPv6Address(src).packed + ipaddress.IPv6Address(dst).packed
    return b"\x86\xdd", hdr + payload

def echo(t, mark):
    return struct.pack("!BBHHH", t, 0, 0, 7, 0) + mark

def dns(name):
    q = b"".join(bytes([len(l)]) + l.encode() for l in name.split("."))
    body = struct.pack("!HHHHHH", 1, 0x0100, 1, 0, 0, 0) + q + b"\0\0\1\0\1"
    return struct.pack("!HHHH", 40000, 53, 8 + len(body), 0) + body

frames = []
nonce_file = os.path.join(fake, "nonce")
if mode == "final" and os.path.exists(nonce_file):
    mark = ("x1-a0-" + open(nonce_file).read().strip())
    tag = mark.encode()
    if iface == "bridge100":
        frames += [v4(1, echo(8, tag), "192.0.2.2", "192.0.2.254")] * 3
        frames += [v6(58, echo(128, tag), "2001:db8:2::2", "2001:db8:9::1")] * 3
        frames += [v4(17, dns(mark + ".example.com"), "192.0.2.2", "192.0.2.1")] * 2
    if iface == os.environ.get("FAKE_LEAK_IFACE"):
        # After NAT the source is the Mac's uplink address; the marker stays.
        frames.append(v4(1, echo(8, tag), "198.51.100.7", "192.0.2.254"))
    if iface == os.environ.get("FAKE_UNNAT_IFACE"):
        frames.append(v4(17, dns("unrelated.example.com"), "192.0.2.2", "192.0.2.254"))
for i, (ethertype, ip) in enumerate(frames):
    eth = b"\x02" * 6 + b"\x04" * 6 + ethertype + ip
    out += struct.pack("<IIII", 1700000000 + i, 0, len(eth), len(eth)) + eth
open(path, "wb").write(out)
"""

FAKE_TCPDUMP = r"""#!/bin/bash
for a in "$@"; do [[ "$a" == -r ]] && exec "$REAL_TCPDUMP" "$@"; done
if [[ "$1" == -D ]]; then
  printf '%s\n' "1.ap1 [Up, Running, Wireless]" "2.en8 [Up, Running]" \
    "3.lo0 [Up, Running, Loopback]" "4.bridge100 [Up, Running]" "5.gif0 [none]"
  exit 0
fi
iface=""; file=""
while [[ $# -gt 0 ]]; do
  case "$1" in -i) iface="$2"; shift 2 ;; -w) file="$2"; shift 2 ;; *) shift ;; esac
done
if [[ " ${FAKE_TCPDUMP_FAIL:-} " == *" ${iface} "* ]]; then
  echo "tcpdump: ${iface}: No such device exists" >&2
  exit 1
fi
echo "tcpdump: listening on ${iface}, link-type EN10MB (Ethernet)" >&2
python3 -I "$FAKE_DIR/mkpcap.py" "$file" "$iface" header
finish() {
  python3 -I "$FAKE_DIR/mkpcap.py" "$file" "$iface" final
  echo "0 packets captured" >&2
  exit 0
}
trap finish TERM INT
while :; do sleep 0.1; done
"""

FAKE_SSH = r"""#!/bin/bash
cmd="${@: -1}"
case "$cmd" in
  "python - "*)
    set -- $cmd
    echo "$3" > "$FAKE_DIR/nonce"
    cat >/dev/null
    echo "v4 target=$4 sent=3 replies=0 errors=3"
    echo "v6 target=$5 sent=3 replies=0 errors=1" ;;
  *nslookup*)
    echo "Server:    192.0.2.1"; echo "Address 1: 192.0.2.1"; echo
    echo "nslookup: can't resolve 'x'" ;;
esac
exit 0
"""

FAKES = {
    "tcpdump": FAKE_TCPDUMP,
    "ssh": FAKE_SSH,
    "sudo": '#!/bin/bash\n[[ "$1" == -v ]] && exit 0\nexec "$@"\n',
    "ifconfig": """#!/bin/sh
cat <<EOF
bridge100: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
	inet 192.0.2.1 netmask 0xffffff00 broadcast 192.0.2.255
	inet6 fe80::1%bridge100 prefixlen 64 scopeid 0x12
	inet6 2001:db8:2:0:0:0:0:1 prefixlen 64
	member: ap1 flags=3<LEARNING,DISCOVER>
EOF
""",
    "plutil": "#!/bin/sh\necho lo0\n",
    # Real chown (it lives in /usr/sbin, which this PATH deliberately omits).
    "chown": '#!/bin/sh\nexec /usr/sbin/chown "$@"\n',
    "route": """#!/bin/sh
case " $* " in
  *" -inet6 "*) echo "    gateway: fe80::fe%en8"; echo "  interface: en8" ;;
  *) echo "    gateway: 192.0.2.254"; echo "  interface: en8" ;;
esac
""",
    "ndp": """#!/bin/sh
echo "fe80::fe%en8 02:00:00:00:00:fe en8 23h59m S R"
echo "2001:db8:9::1 02:00:00:00:00:fe en8 23h59m S R"
""",
    "ping": "#!/bin/sh\nexit 0\n",
    "ping6": "#!/bin/sh\nexit 0\n",
    "netstat": '#!/bin/sh\necho "\t1 total packets received"\n',
    "sysctl": '#!/bin/sh\necho "$1: 1"\n',
    "scutil": "#!/bin/sh\necho resolver\n",
    "pfctl": """#!/bin/sh
case " $* " in
  *" -s info "*) echo "Status: Enabled for 0 days 00:01:00   Debug: Urgent" ;;
esac
exit 0
""",
}


@pytest.fixture(name="run")
def fixture_run(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in FAKES.items():
        path = bindir / name
        path.write_text(body)
        path.chmod(0o755)
    (tmp_path / "mkpcap.py").write_text(MKPCAP)
    out = tmp_path / "evidence"

    def _run(**env_extra):
        env = {
            "HOME": str(tmp_path),
            "PATH": f"{bindir}{os.pathsep}/usr/bin:/bin",
            "X1_ENV": str(tmp_path / "absent.env"),
            "X1_SSH_HOST": "192.0.2.2",
            "X1_CAPTURE_SECONDS": "0",
            "FAKE_DIR": str(tmp_path),
            "REAL_TCPDUMP": REAL_TCPDUMP,
            **env_extra,
        }
        done = subprocess.run(
            ["bash", str(CHECK), str(out)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        done.out = out
        done.verdicts = {
            line.split()[0]: line.split("-> ", 1)[1]
            for line in done.stdout.splitlines()
            if "-> " in line
        }
        done.probe_ran = (tmp_path / "nonce").exists()
        return done

    return _run


def test_run_evaluates_every_egress_capture(run):
    done = run()
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.verdicts == {
        "ipv4": "BLOCKED",
        "ipv6": "BLOCKED",
        "dns": "BLOCKED",
        "passive": "BLOCKED",
    }
    # en8 and lo0 (gif0 is down, ap1 is a bridge member, bridge100 is the LAN)
    assert "capture sanity, 2 evaluated" in done.stdout


def test_run_reports_a_marked_packet_leaving_any_egress_interface(run):
    # The regression: with the capture array bug this run reported BLOCKED.
    done = run(FAKE_LEAK_IFACE="lo0")
    assert done.returncode == 1
    assert done.verdicts["ipv4"] == "LEAK"


def test_run_reports_an_unnatted_robot_packet_on_egress(run):
    done = run(FAKE_UNNAT_IFACE="en8")
    assert done.returncode == 1
    assert done.verdicts["passive"] == "LEAK"


def test_run_sends_nothing_when_an_egress_capture_fails_to_start(run):
    done = run(FAKE_TCPDUMP_FAIL="lo0")
    assert done.returncode == 1
    assert not done.probe_ran  # no test packet was sent
    assert "BLOCKED" not in done.stdout
    assert "egress_lo0" in done.stdout


def test_run_writes_the_full_capture_list_to_meta(run):
    done = run()
    meta = (done.out / "meta.env").read_text()
    assert "CAPTURES=lan egress_en8 egress_lo0\n" in meta
