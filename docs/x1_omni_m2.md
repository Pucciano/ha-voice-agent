# Deebot X1 OMNI — Milestone 2: persistent local access

This runbook is **Milestone 2** of taking an Ecovacs Deebot X1 OMNI off the
Ecovacs cloud and under local Home Assistant control. It continues from
[Milestone 1](x1_omni_root.md) (UART root + verified firmware backups) and
covers a controlled factory reset, a verified post-reset baseline, and a
**key-only SSH login** served by a static Dropbear staged entirely under the
writable `/data` partition — with **no RootFS or firmware write**. The first
write to the RootFS UBI volume is deliberately deferred to a separate,
explicitly-approved step (M2.5).

All device-specific values (addresses, SSIDs, serials, key fingerprints) live in
`~/.config/aivi/x1.env` and the local handoff, **never in this repository**. This
document uses the `192.0.2.0/24` documentation range and placeholders; substitute
your own values from `x1.env`.

## Milestone status

| Milestone | Scope | Status |
|---|---|---|
| M2.0 | Controlled factory reset + verified post-reset baseline backup | Done |
| M2.1 | Dropbear 2026.94 + Ed25519 key-only SSH (manual start) | Tested |
| M2.2 | Reproducible SSH start script | Tested |
| M2.3 | WLAN + boot persistence | In progress |
| M2.4 | Modified SquashFS prepared **offline** (`/etc/rc.local` hook) | Pending |
| M2.5 | Controlled RootFS flash | **Not approved** |

"Tested" means verified on this unit; it is not a claim that an unattended
cold-start or a RootFS reflash has been proven (see Known limitations).

## Device baseline (confirmed; re-read before each stage)

- Horizon Hobot X3, AArch64, Linux 4.14.74, U-Boot 2018.09, 512 MiB SPI-NAND.
- RootFS: read-only SquashFS, static UBI volume `ubi0_0` on `mtd5`.
- Writable storage: UBIFS `/data`, dynamic `ubi1_0` on `mtd8`.
- Root account: uid/gid 0, home **`/root`**, login shell `/bin/sh`.
- Original `/etc/shells` lists **only** `/bin/bash`.
- Original `/etc/rc.local` is empty and is executed by `/etc/rc.sysinit`
  **after** the daemon-start loop (call site confirmed).
- `autostart.sh` is present but **disabled** in `/etc/rc.conf` (`!autostart.sh`).
- On-device interpreter is **Python 2.7.14** (so `python -I`, added in 3.4, is a
  host-side measure only — it is unavailable on the robot).

## M2.0 — factory reset and verified baseline

A controlled factory reset was run from the UART root shell, then the full
post-reset state was imaged and verified independently on the robot and the Mac.
Comparing the pre-reset (M1) and post-reset (M2.0) generations:

- **Only `mtd8` (`userdata`) changed.** All of `mtd0`–`mtd7`, including OOB, are
  byte-identical across the reset.
- The post-reset state is **not** a pristine factory image — some device-specific
  data survived the vendor reset.
- The original RootFS (`ubi0_0`, 83,177,472 B) is unchanged and a verified copy is
  staged on-device at `/data/recovery/rootfs_ubi0_0.img` for a U-Boot restore.

Two independent restore generations therefore exist: **M1** (pre-reset) and
**M2.0** (clean post-reset baseline before any modification). A *verified image*
and a *practically-proven restore path* are tracked as separate statuses — an
interrupted UBI update can leave a corrupted volume, so holding a good image is
not the same as having demonstrated a restore.

## M2.1 / M2.2 — Dropbear SSH over the isolated LAN

SSH is provided by a statically-linked Dropbear **2026.94** staged under `/data`;
nothing is installed into the read-only RootFS. On-device layout:

```text
/data/local/
├── bin/
│   ├── dropbearmulti            # static AArch64 multi-call binary
│   ├── dropbear     -> dropbearmulti
│   └── dropbearkey  -> dropbearmulti
├── ssh/
│   ├── authorized_keys          # client public key (device-specific)
│   └── dropbear_ed25519_host_key
└── start-ssh.sh                 # see scripts/x1/device/start-ssh.sh
```

The Mac holds the matching client private key at `~/.ssh/id_ed25519_x1` (no
passphrase, for local automation — never displayed, copied into the repository,
or transmitted). The server host key and client key, and their fingerprints, are
recorded only in the local handoff.

### Build provenance (Dropbear 2026.94)

- Source: official Dropbear `2026.94` release tarball,
  SHA-256 `e098034a843699200c8c977a991fff73159735bf795d5f72ef672c41a6b1ae81`.
- Build environment: `alpine:3.23`, platform `linux/arm64`, in Docker. For a
  reproducible build the container **digest** and toolchain versions must also be
  pinned (a floating tag can later resolve to a different image).
- Configure: `LDFLAGS="-static -no-pie" ./configure --enable-static --disable-zlib`.
- Build: `make -j2 PROGRAMS="dropbear dropbearkey" MULTI=1`.
- Result: `dropbearmulti`, SHA-256
  `678d36e172916779477c0c4a7f9819cc42309a5a0e8f98b5a7d17e2d89d312b3`, `file`
  reports *ELF 64-bit LSB, ARM aarch64, statically linked*. The current binary is
  **not stripped** (carries debug info); stripping for size is a later option.

A reproducibility build (`scripts/x1_build_dropbear.sh`) re-creates this binary
for provenance — it must **not** replace the running, tested binary. It fails
closed unless **both** the builder image is pinned by digest
(`X1_ALPINE_REF=alpine@sha256:<digest>`) **and** every toolchain package is
pinned to an exact version (`X1_BUILD_DEPS="build-base=<ver> zlib-dev=<ver>"`);
`X1_ALLOW_UNPINNED=1` is the only, explicit opt-out for a trial build. It logs
the resolved digest and installed package versions.

**Open:** the image digest and package versions of the original M2.1 build were
not recorded, so a fully pinned build environment has not been chosen yet;
until it is, every rebuild is an explicitly unpinned trial and the build
environment counts as **not reproducible**.

### Start script contract

`scripts/x1/device/start-ssh.sh` is the tested M2.2 script. The exact tested
artifact (SHA-256
`8f5e87f1d9a482916c25b9c2fbece7e24f58caae0c1d70c543de85dc77de7084`) is preserved
outside the repository; the committed copy is identical to it **except** the
management-address default is the `192.0.2.0/24` documentation example instead of
the real address (set `X1_SSH_IP` for a real run). It starts Dropbear
**key-only** and reconciles two factory quirks in RAM, never in the SquashFS:

1. root's login shell `/bin/sh` is not in `/etc/shells` → a corrected copy is
   bind-mounted over `/etc/shells`;
2. `/root` has nonstandard ownership while Dropbear enforces secure ownership on
   the `authorized_keys` path → a root-owned RAM home under `/run/x1-ssh/` is
   bind-mounted over `/root`, and the key is copied in.

Both bind-mounts are volatile and vanish on reboot. Environment inputs:

| Variable | Default | Meaning |
|---|---|---|
| `X1_SSH_IP` | `192.0.2.2` (example; real value in `x1.env`) | management address to bind |
| `X1_SSH_PORT` | `2222` | listen port — see Known limitations |
| `X1_SSH_WAIT` | `0` | seconds to wait for the WLAN address before failing |

Dropbear is invoked with `-E -s -g -j -k -D /root/.ssh -r <host key> -p
<ip>:<port> -P /run/x1-ssh/dropbear-<port>.pid` (password auth off; local and
remote forwarding off). The script never generates or replaces key material.

### Verified behaviour

- Dropbear runs as root on the isolated WLAN; Ed25519 public-key auth succeeds and
  password auth is refused.
- A PID file is written under `/run/x1-ssh/`; re-invocation recognises an existing
  daemon rather than starting a second one.
- A **manual** restart after a reboot succeeds.

## File transfer

Files are moved to and from the robot over the **existing SSH** connection
(`ssh … 'cat > …'` with a remote `sha256sum` check), not a separate
unauthenticated service. See `scripts/x1_push.sh` / `make x1-push`. A verified
push:

1. checks the destination **lexically** on the Mac (absolute, restricted
   characters, no `..`, under an allowed prefix, default `/data/`);
2. on the robot, before **every** step (receive, checksum, rename, cleanup),
   enters the physically resolved target directory with `cd -P` and refuses it
   unless `pwd -P` still lies under the (also resolved) allowed prefix — so a
   symlinked parent directory cannot redirect the write outside `/data`; all file
   operations then use bare names inside that checked directory;
3. refuses a directory (or a symlink to one) as destination before writing;
4. receives into `<name>.part` with noclobber (`set -C`), so a stale partial or a
   planted symlink is refused, never followed or truncated;
5. compares the remote SHA-256 with the local value, then sets the mode and
   promotes with an atomic `mv` (a symlink at the destination is replaced, not
   written through); on any failure after receiving, the partial is removed.

These defences are tested by running the exact generated remote commands in real
shells on a temporary tree with real symlinks (`tests/x1/test_push_fs.py`: `sh`,
`dash` when installed, and BusyBox ash with
`X1_TEST_BUSYBOX_IMAGE=alpine:3.23`, a locally cached image that is never
pulled). They have not yet been run on the robot's own BusyBox.

`scripts/x1_ssh.sh` and `scripts/x1_push.sh` share one resolver
(`scripts/x1_ssh_env.sh`): each of `X1_SSH_HOST`, `X1_SSH_PORT`, `X1_SSH_USER`
and `X1_SSH_KEY` comes from the environment, else `x1.env` (`X1_ENV`), else the
default (`2223`, `root`, `~/.ssh/id_ed25519_x1`). An explicitly configured key
that does not exist is an error, not a silent fallback.

## Known limitations and open items

See [x1_omni_known_issues.md](x1_omni_known_issues.md) for the full list. The
load-bearing ones for M2.3+:

- **Unattended cold-start is unproven.** Only a manual reconnect-then-start after
  reboot has been shown; a boot hook is not yet installed.
- **Port is inconsistent** between `start-ssh.sh` (defaults to `2222`) and the
  combined bootstrap `start.sh` (passes `2223`); M2.3 reconciles this.
- **WAN isolation is assumed, not measured** — see M2.3 / isolation proof.
- The boot hook, when built, targets `/etc/rc.local` only (not `autostart.sh` or
  `telnetd`) and must be prepared **offline**; no RootFS write happens before M2.5.

## Next stages

- **M2.3** — prove WAN isolation (IPv4 **and** IPv6); develop an address-independent
  `start.sh` bootstrap that reconnects WLAN without disturbing the `wlan1` station
  AP, waits for a lease, and starts the hardened SSH logic; harden the start
  script (strong success check, port reconciliation, idempotency) with regression
  tests on a separate test port.
- **M2.4** — prepare the `/etc/rc.local` change in a modified SquashFS **offline**,
  with a metadata-aware diff proving only that one file changed, and confirm the
  image fits the static volume (payload 83,177,472 B = 79.32 MiB ≤ capacity
  104,882,176 B = 100.02 MiB).
- **M2.5** — the controlled RootFS flash, behind a separate approval gate.

Local Valetudo development and offline tests (**M3.0**, the X1 OMNI robot
implementation tracked separately under `Pucciano/Valetudo`) run **now, in
parallel** with M2.3 and do not wait for boot persistence. Only installing
Valetudo on the robot, movement and other state-changing device tests stay gated
on stable boot and network persistence, each with its own approval.
