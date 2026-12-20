# Deebot X1 OMNI — Phase A0: proving cloud isolation

Phase A0 is the first gate of M2.3 (see [x1_omni_m2.md](x1_omni_m2.md)): before
any further WLAN, reboot or movement test, it must be **proven**, not assumed,
that the robot cannot start connections beyond its own LAN, over IPv4 **and**
IPv6. This document records the method, the measured state, the prepared pf
anchor, and what is still open.

Addresses, SSIDs and raw captures stay in the private evidence directory
(`~/x1-omni-backup/isolation/<time>/`); this document uses roles, not values.

## Scope

This isolation covers **only the development environment**: the robot joined to
the Mac's Internet Sharing hotspot. It says nothing about any other network.

> **Out of scope:** joining the robot to the production IoT WLAN. That network
> may well provide internet access. Isolating the robot there needs its own
> rule on the network's firewall (OPNsense), designed and verified separately
> **before** the robot ever joins it. Nothing here substitutes for that.

## Topology (development environment)

- The robot's `wlan0` is a client of the Mac's hotspot; the Mac bridges the Wi-Fi
  AP (`ap1`) into `bridge100` and serves DHCP (`bootpd`), IPv6 router
  advertisements and a DNS proxy (`mDNSResponder`) there.
- The robot's `wlan1` is its own access point for the docking station; it is not
  routed through the Mac and must not be disturbed.
- Internet Sharing's configured uplink is **`lo0`**, not the Mac's real uplink.
- IP forwarding is enabled on the Mac for IPv4 and IPv6.
- The robot holds an IPv4 default route and an IPv6 default route via the Mac,
  and resolves names through the Mac's proxy **and** an external public resolver.
- The robot's vendor software tries to resolve the vendor's cloud MQTT broker
  roughly every five seconds; vendor cron jobs (`autoOTA.sh`,
  `check_upload_deebot_bt_log.sh`) run hourly.

## Measured state (2026-11-29, before any change)

Effective pf rules (`pfctl -vv -s rules` over every anchor) contain **no block
rule at all**. Internet Sharing loads, per address family:

- `pass on bridge100 all … keep state rtable 1` — bridge traffic is routed in a
  separate routing table;
- `nat on lo0 … from <robot LAN> to any -> (lo0:0)` — NAT only towards `lo0`.

Any isolation therefore rests **solely** on Internet Sharing's uplink being
`lo0`. Changing the sharing source to the real uplink would give the robot
internet access with NAT, over IPv4 and IPv6, with no rule standing in the way.

A first evidence run showed no robot-sourced packet on the default uplink and
ICMP "unreachable" answers from the Mac to test pings. Review found that run
**not conclusive**, and it is kept only as an observation:

1. The uplink capture filtered on the robot's *original* source address, which
   NAT rewrites; forwarded DNS queries of the Mac's proxy were not captured
   either. "0 packets" did not exclude translated traffic.
2. It captured only the default-route interface, not the configured sharing
   uplink `lo0` (the NAT target).
3. The ping target was TEST-NET-1 (RFC 5737), which is never routed; a failed
   ping there cannot distinguish isolation from an unreachable target.
4. DNS: neither the Mac's replies nor queries the Mac itself forwards were
   captured, so "the proxy forwards nothing" was not shown.

A0 therefore stays **incomplete for IPv4 and IPv6** until the corrected check
below has run, before and after the anchor is activated.

### Corrected baseline (2026-11-29, anchor not loaded)

First run of the corrected check, with the Mac's own IPv4 and IPv6 routers as
targets (both positive controls passed):

| Test | Robot sent (marked) | Marked on any egress interface | Replies | Verdict |
|---|---|---|---|---|
| IPv4 echo | 3 | 0 | 0 | BLOCKED |
| IPv6 echo (ctypes probe) | 3 | 0 | 0 (Mac answered ICMPv6 unreachable) | BLOCKED |
| DNS `<marker>.example.com` via the Mac proxy and the external resolver | 32 (8 queries, 4 tries each) | 0 | none from either | BLOCKED |

Egress captures demonstrably worked (the default uplink and `lo0` recorded the
Mac's own traffic); no un-NATed robot-sourced packet left the Mac. This shows
the **current** configuration blocks the robot — through Internet Sharing's
`lo0` uplink and `rtable 1`, not through any filter rule — so it is a valid
pre-activation baseline, not yet the A0 result.

Reviewing this run's numbers found three tooling faults, fixed before any
re-run (verdicts were unaffected; counts were re-derived from the raw data):
DNS packets were counted per matching *line* (the name appears in tcpdump's
header and payload, giving 64 instead of 32); the robot's IPv6 count included
the Mac's own ICMPv6 error (the Mac's bridge address shares the robot's
prefix); and ICMPv4 errors were not recognised because they quote only 8 bytes
of the original message, without the marker — the probe now matches the quoted
echo identifier instead. Captures now run without promiscuous mode (`-p`),
which several Apple interfaces reject and which is not needed for the Mac's own
and forwarded traffic, and the verdict lists per-interface packet counts as a
capture sanity check.

## Corrected evidence method (`scripts/x1_isolation_check.sh`)

Read-only on the Mac (no pf, sysctl or sharing change; sudo only to read pf and
run tcpdump); nothing is written to the robot.

| Gap | Correction |
|---|---|
| NAT hides the source | every test packet carries a unique marker `x1-a0-<nonce>` (ICMP payload, DNS query name) and is searched by that marker |
| wrong interface | egress is captured on **every** interface except the bridge and its members (incl. `lo0`, the default uplink, tunnels); down interfaces are listed as skipped |
| unroutable target | targets must be **proven reachable**: the Mac pings each one first; defaults are the Mac's IPv4 and IPv6 default router, through which every internet path leads. A failed control makes the test *NOT EVALUABLE*, never *BLOCKED* |
| DNS not observed | the robot queries `<marker>.example.com` via the Mac's proxy and its external resolver; the bridge capture records the proxy's replies, the egress captures record any forwarded query (the Mac's upstream DNS is plain, so the marker is visible) |

Per test the verdict is *BLOCKED* only when the control passed, the marked
packet demonstrably left the robot (bridge capture), no marked packet appeared
on any egress interface, and the robot received no reply.

**Fail closed.** Every capture must be running and report "listening on"
before the robot sends a single test packet; otherwise no test is run. Before
any verdict, every recorded capture file must exist, carry a pcap header, read
back without error, and its tcpdump log must show no error. A missing,
failed or unreadable capture, or missing probe/DNS output, gives *NOT
EVALUABLE*, never *BLOCKED*. The exit status is 0 only when every test that ran
is *BLOCKED*. `--evaluate <dir>` re-runs the evaluation from a run's raw data
and `meta.env` (parsed as data, never sourced) without sudo. The capture list
must contain the bridge capture and at least one egress capture, and the
verdict states how many egress captures were evaluated. A passive check over
the whole window counts packets on any egress interface that still carry a
robot-LAN source address (the Mac's own bridge addresses excluded); any such
packet is a *LEAK*. pf rules and counters
are recorded before and after, so an active anchor can be shown to have decided
the test packets.

**IPv6 without extra software.** The robot's Python 2.7 lacks IPv6 support
(`socket.has_ipv6` is false), but the kernel has it and `ctypes` is present.
`scripts/x1/device/a0_probe.py` is piped into the robot's Python over SSH; it
sends marked ICMPv6 echo requests through a raw socket with libc's
`inet_pton()`/`sendto()` via `ctypes` (the kernel computes the ICMPv6
checksum). A read-only check on the robot confirmed `inet_pton`, raw ICMPv4 and
raw ICMPv6 sockets work; no extra binary is needed.

```bash
X1_SSH_HOST=<robot address> scripts/x1_isolation_check.sh
```

## Isolation anchor (prepared, not active)

`scripts/x1/mac/pf.x1-isolation.conf`, managed by `scripts/x1_isolation_pf.sh`.

- **Primary barrier on entry to `bridge100`**, before routing or NAT: everything
  the robot LAN *starts* is dropped (`block drop in log quick on bridge100 all`).
- **Only required protocols** before it: DHCPv4 with the Mac (limited broadcast
  and unicast to the Mac), IPv6 router solicitation to all-routers, and
  neighbour solicitation/advertisement to the Mac's addresses, link-local or
  solicited-node groups. No blanket broadcast, multicast or ULA pass; no DNS, no
  MLD, no DHCPv6.
- **No literal addresses**: only the interface and its dynamic address set
  `(bridge100)`, evaluated at packet time.
- **Existing sessions survive**: pf matches states before rules, so the
  Mac-initiated SSH session (and backup transfers, where the robot listens and
  the Mac connects) continue. Stale robot-initiated states are killed with
  `pfctl -k <robot address>`, which only removes states originating from the
  robot.
- **Position**: loaded as `com.apple/100.x1-isolation`, evaluated through the
  main ruleset's `anchor "com.apple/*"` (@0) before
  `anchor "com.apple.internet-sharing"` (@1), and sorting before Apple's own
  child anchors. All rules are `quick`. `load` refuses unless pf is enabled and
  this order holds. The decisive proof is the counters: after activation the
  check must show the anchor's block rule counting the marked test packets.
- **No egress rule**: an "out on ! bridge100 … to ! self" rule was tried and
  rejected — pfctl expands `! self` statically into one `to ! <address>` rule
  per address, which blocks traffic to all *other* addresses, and it would catch
  the Mac's own traffic over `lo0`.

The parse was verified without root (`pfctl -n` prints the expanded rules:
nine pass rules for DHCPv4/ND, then the block rule last).

### Activation (separate approval)

```bash
scripts/x1_isolation_pf.sh check     # parse only, no root
X1_SSH_HOST=<robot address> scripts/x1_isolation_pf.sh load
```

`load`:

1. preflight (pf enabled, `com.apple/*` evaluated before Internet Sharing's
   anchor, bridge present) and a parse of the rules;
2. **aborts without touching pf** if SSH to the robot already fails, if the
   robot's station clients on `wlan1` (`iw dev wlan1 station dump`, read only)
   cannot be read, or if **no** station client is associated - then "the count
   must not drop" would prove nothing. `X1_PF_ALLOW_NO_STATION=1` loads anyway
   and reports the station link as **UNVERIFIED**;
3. asks for confirmation, loads the anchor and kills stale robot-initiated
   states;
4. requires a **new** SSH session to succeed and the number of station
   clients not to drop; otherwise it **rolls back automatically**: it flushes
   its own anchor and exits 1 only when a **successful** listing confirms the
   anchor is empty. If the rules cannot be listed (rollback *unconfirmed*) or
   rules remain (*incomplete*), it exits 3; the flush status alone is never
   trusted. An interruption between loading and these checks rolls back too.

Every SSH check is time-limited (`ConnectTimeout` plus a hard watchdog,
`X1_PF_SSH_TIMEOUT`, default 20 s), so an unreachable robot cannot stall the
activation.

**Temporary activation test (A0 completion).** A fresh baseline check,
`load`, then a second check: A0 is complete only when the second run shows
every test *BLOCKED*, the anchor's block rule counter has risen by the marked
test packets, a new SSH session works and the station client is still
associated.

### Rollback

```bash
scripts/x1_isolation_pf.sh unload    # = sudo pfctl -a com.apple/100.x1-isolation -F rules
```

This flushes **only this anchor's rules** and succeeds only when a successful
listing confirms the anchor is empty (exit 3 otherwise). Never use `pfctl -F all` or
`-F states` for rollback: they would also drop the SSH session and Internet
Sharing's own states. Disabling pf (`pfctl -d`) is not a rollback either; it
would remove Internet Sharing's rules as well.

### Persistence (later, separate step)

The anchor is volatile: it disappears on reboot or when pf is reloaded, and its
interplay with Internet Sharing restarts is not yet verified. Making it
persistent (e.g. a LaunchDaemon) must account for the start order with Internet
Sharing, which loads its own anchors and enables pf when it starts.

## Activation test (2026-11-29, anchor loaded and left active)

Sequence: corrected baseline check, `load`, second check. During `load` no
station client was associated on `wlan1`: the robot's station AP had been
stopped by the robot itself (`cfg80211_rtw_stop_ap`, `wlan1` down, `hostapd`
not running) about 45 minutes **before** loading and between two check runs;
no check or load step touches `wlan1`. The station-client criterion therefore
could not be verified in this run (the refusal for a zero baseline was added
afterwards).

The run itself exposed a tooling fault: in a normal run the capture names were
a bash array and the evaluation expanded only its first element, so **no
egress capture was evaluated** (visible as an empty capture-sanity line; the
tests had only exercised `--evaluate`). Both runs were re-evaluated from their
complete raw data after the fix, with all 18 egress interfaces:

| Test | Baseline (no anchor) | Anchor active |
|---|---|---|
| IPv4 echo to the Mac's router | BLOCKED (3 sent, 0 egress; the Mac returned 3 ICMP unreachable) | BLOCKED (3 sent, 0 egress; **no** ICMP error: dropped before routing) |
| IPv6 echo to the Mac's router | BLOCKED (3 sent, 0 egress, 3 ICMPv6 unreachable) | BLOCKED (3 sent, 0 egress, no ICMPv6 error) |
| DNS marker name via proxy + external resolver | BLOCKED (32 packets, no reply, no forwarding) | BLOCKED (32 packets, no reply, no forwarding) |
| Robot-LAN-sourced packets on any egress interface | 0 | 0 |
| Isolation anchor block rule | not loaded | 1 packet at load → **83** after the run |

The disappearance of the Mac's ICMP errors together with the rising block
counter shows the anchor decides robot-started packets on entry to the bridge,
before Internet Sharing's routing - the precedence the design relies on. A
**new** SSH session to the robot succeeded after loading, and further SSH
sessions keep working with the anchor active.

## Capture window (temporary exception for the cloud protocol work)

For the work on a local replica of the vendor cloud, the robot has to reach
a capture server on the Mac and finish its onboarding checks. That is a much
wider hole than the OTA window, so it is a separate anchor that is loaded only
for a capture session:

- Rules: [`scripts/x1/mac/pf.x1-capture-window.conf`](../scripts/x1/mac/pf.x1-capture-window.conf),
  loaded by [`scripts/x1_capture_window.sh`](../scripts/x1_capture_window.sh)
  (`make x1-capture-window-check` / `-status` / `-load` / `-unload`).
- Anchor `com.apple/051.x1-capture-window`: it sorts after
  `050.x1-ota-window` and **before** `100.x1-isolation`, so its `pass quick`
  rules win; the isolation anchor is never modified.
- Scope: everything the robot (`X1_SSH_HOST`) and an optional phone
  (`X1_PHONE_ADDR`) start is passed, to the Mac and through a NAT out the Mac's
  WAN interface (`X1_WAN_IF`, default: the default route) to the internet. The
  robot's DNS (UDP 53) is redirected to a local DNS container on port 15353,
  which logs the names and points the cloud hosts at the Mac. Every other host
  on the robot LAN stays blocked.
- **The robot has internet access while the window is loaded.** Its cloud
  traffic only stays local because the robot's `/etc/hosts` and the DNS
  container redirect the cloud hosts to the Mac.
- Addresses come from `x1.env` and the environment at load time
  (`pfctl -D`), so none is written in the repository. `load`/`unload` need
  `sudo`; the anchor is volatile (gone on reboot or pf reload). Run
  `make x1-capture-window-unload` as soon as the session is over.

## Status

| Item | Status |
|---|---|
| Effective rules inspected | done — no block rule; isolation rests on the `lo0` sharing uplink |
| IPv4 controlled test with reachable target, marker, all egress interfaces | BLOCKED before and with the anchor (re-evaluated after the capture-list fix) |
| IPv6 controlled test | BLOCKED before and with the anchor (ctypes probe, no extra binary) |
| DNS forwarding by the Mac proxy | no reply, no forwarding, before and with the anchor |
| Isolation anchor | **loaded** (2026-11-29, volatile until reboot or pf reload) |
| Anchor counters proving precedence | shown: block counter 1 → 83, Mac ICMP errors 3 → 0 |
| New SSH session with the anchor active | shown |
| Station client on `wlan1` unaffected | **open** - station AP was down before loading (robot-side), not verifiable in this run |
| Persistence across reboot / sharing restart | open (separate step) |
| Capture window anchor | prepared, loaded only for capture sessions |
| Production IoT WLAN (OPNsense) | **out of scope** |
