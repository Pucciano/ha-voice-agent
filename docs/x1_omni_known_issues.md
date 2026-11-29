# Deebot X1 OMNI — known issues and lessons learned

A running record of the problems met while taking the X1 OMNI local, so a later
developer or agent does not repeat the failed attempts. Each lesson maps to a
regression test or an explicitly-documented manual check. See
[x1_omni_root.md](x1_omni_root.md) (M1) and [x1_omni_m2.md](x1_omni_m2.md) (M2).

Status legend: **verified** (reproduced and covered by a test/check) ·
**open** (understood but not yet closed) · **experimental** (observed, not
confirmed).

## Lessons that became tests or checks

| # | Symptom / earlier bug | Root cause | Guard |
|---|---|---|---|
| 1 | Dropbear rejected the login: root's shell not allowed | root uses `/bin/sh`, but `/etc/shells` lists only `/bin/bash` | `/etc/shells` bind-mount; test asserts `/bin/sh` is present after bootstrap |
| 2 | Dropbear refused the authorized key | `/root` has nonstandard uid/gid; Dropbear enforces secure ownership on the key path | RAM root-owned `/root` bind-mount + `-D /root/.ssh`; test asserts owner/mode of the key path |
| 3 | Start reported success with no daemon | PID file read before the daemon had written it (start race) | wait-for-PID loop; test for the race and for a stale PID file |
| 4 | A second SSH server came up on port 2222 | `start-ssh.sh` defaults to `2222` while `start.sh` passes `2223` | reconcile to a single source of truth; idempotency test (no duplicate daemon) |
| 5 | WLAN not connected after a reboot | the runtime WPA network is not persisted across boot | cold-start + reconnect test (M2.3); proof stays **open** until a boot hook is approved |
| 6 | Bootstrap tied to a fixed address | `start-ssh.sh`/`start.sh` hard-wire a fixed management address (shown as `192.0.2.2`) | make the bootstrap address-independent; test with a changing IPv4 |
| 7 | Vendor AP mistaken for a recovery AP | `wlan1` is the OMNI **station** AP (Espressif client), not a spare | station-protection checks; never `killall hostapd\|dnsmasq\|wpa_supplicant`, verify the station link before/after any network test |
| 8 | Log timestamps in the year 2011 | device clock reverts to ~Jan 2011 without NTP | use an external host timestamp for evidence/log correlation; documented check |

## Open issues (not yet closed)

| # | Issue | Why it matters | Planned close |
|---|---|---|---|
| A | **WAN isolation assumed, not measured** — X1 has IPv4 **and** IPv6 default routes to the Mac; the Mac forwards both; effective filter rules not yet inspected | the robot could reach Ecovacs before isolation is proven | M2.3 Phase A0: effective rules + counters/capture + one controlled test, both protocols |
| B | **Weak start success check** — a live PID of *any* process counts as success; no check that it is Dropbear with the intended args, nor that it listens on the intended address | an address change or PID reuse yields a false success | M2.3 Phase C hardening + test |
| C | **`authorized_keys` copied before the running-server check** — the key is staged into the RAM home before the script decides whether a daemon already runs | a separate test port alone does **not** isolate test from live (shared `/run/x1-ssh/home`, `/root`, `/etc/shells`) | Phase C: split local-path tests vs approved on-device tests; reorder checks |
| D | **Unattended cold-start unproven** | the whole point of M2.3 | after an approved boot-hook install (M2.4 → M2.5) |
| E | **RootFS reflash unproven** — `ubi write` not run on this unit; 4 KiB YMODEM proves transport, not an ~83 MiB image; bootloader integrity checks not fully excluded | bricking risk | M2.5, separate approval gate |

## Noncritical observations

- Dropbear logs missing/invalid `lastlog`/`wtmp` paths. Benign; does not block
  authentication or shell access.
- During one reboot, `medusa` logged an invalid-pointer error while services were
  being torn down. Recorded as **experimental**; it does not by itself indicate
  filesystem corruption.
- UBI counters `corrupted` and `upd_marker` read `0` at the last check.
