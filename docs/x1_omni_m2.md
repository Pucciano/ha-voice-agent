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
| M2.3 | WLAN persistence (vendor `serv.conf`), reboot-tested | Done |
| M2.4 | Modified SquashFS prepared **offline** (`/etc/rc.local` hook) | Prepared offline |
| M2.5a | Dropbear baked into the RootFS; flashable OTA built **offline** | Done |
| M2.5b | Flashed via the vendor updater; Dropbear auto-starts at boot | **Done (flashed on the unit)** |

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

## M2.3 — WLAN persistence via the vendor `serv.conf`

WLAN reconnection after a reboot does **not** need any custom file or bind-mount:
it reuses the factory mechanism. The vendor `wifi_service` (started at boot by
`/etc/rc.d/wifi_service.sh`) keeps the configured station network in
`/data/config/netmon/serv.conf` on writable `/data`:

```json
{ "services": [ { "type": "WIFI", "ssid": "…", "passphrase": "…" } ] }
```

During app/AWSS setup `wd_hook.sh sta` sends
`netmon_ctl -s /tmp/netmon.sock -j '{"connect":"wifi_connect","ssid":…,"passphrase":…}'`
to `wifi_service`, which connects `wlan0` over the wpa control interface
(`add_network`/`set_network`/`enable_network`) **and** writes `serv.conf` atomically
(`fopen`/`w+`/`rename`). On every boot it reloads `serv.conf` and reconnects. So the
management hotspot is persisted simply by putting it into `serv.conf` — the entry
can be written by hand or via the vendor command; the credentials never leave the
device and are not stored in this repository.

A missing `/data/config/registered.mark` (the cloud "set-up done" marker) does **not**
force AP/pairing at boot on the X3 platform (`start_ap.sh`: "cancle AP mode when
boot" — it only plays a "please configure me" prompt). `/data/log/start_ap.mark`,
if present, keeps `wifi_service` from starting; it is absent here.

**Reboot-tested (2026-11-30, UART attached as the recovery path):** after
`reboot`, the robot came back on the same address purely from the vendor stack —
`wlan0` connected to the management hotspot with **no** `wpa_supplicant.conf`
bind-mount present (`mount | grep -c wpa_supplicant.conf` = 0), a fresh DHCP lease
on the Mac, uptime reset to seconds, and the `wlan1` station AP back up on its own
with a client associated. Dropbear did **not** restart (expected — see M2.4).

## M2.4 — offline `/etc/rc.local` boot hook (prepared, no NAND write)

The only post-daemon boot hook the factory provides is the last line of
`/etc/rc.sysinit`, `sh /etc/rc.local`, and `/etc/rc.local` is an **empty** file in
the read-only SquashFS. No boot script executes anything from `/data`. Auto-starting
Dropbear therefore requires one line in `/etc/rc.local`, i.e. a RootFS change, which
is prepared here **offline** (built and verified on the Mac, **no** NAND write; the
flash is the separate M2.5 gate).

- **Change:** `scripts/x1/device/rc.local` replaces the empty factory
  `/etc/rc.local`. It runs — backgrounded, so boot is never delayed — the `/data`
  bootstrap `scripts/x1/device/start.sh`, which waits (bounded) for the vendor WLAN
  stack to give `wlan0` an address and then starts the hardened Dropbear
  (`start-ssh.sh`) bound to **that** address (so a changing management IPv4 still
  works). WLAN itself is untouched by our code — the vendor stack owns it (M2.3).
- **Build:** the original RootFS (`~/x1-omni-backup/recovery/rootfs_ubi0_0.img`,
  83,177,472 B, SHA-256 `1c172f80…cf0f0`, SquashFS 4.0 / gzip / 128 KiB blocks /
  exportable) is unpacked and repacked with matching parameters in an `alpine:3.23`
  container (`mksquashfs 4.7.4`), replacing only `/etc/rc.local` and keeping its
  factory owner/mode (`121:129`, `644`).
- **Proof that only one file changed:** a metadata manifest diff (type, mode, uid,
  gid, size, symlink target) and a per-file SHA-256 diff of the two extracted trees
  each report exactly one differing path, `/etc/rc.local` (size 0 → 555). The hook
  round-trips out of the rebuilt image unchanged (SHA-256 `385b4fd9…`).
- **Fits the static volume:** modified image 83,177,472 B ≤ UBI volume capacity
  104,882,176 B (≈ 20.70 MiB headroom).
- **Hashes:** modified image SHA-256
  `a9d773c01b7af85838093b1a7fa564fbcf434c5d2daf1ee6602d7deccecbc651`. A
  machine-readable change report is written to `~/x1-omni-tools/m2.4/change_report.json`
  (outside the repository — it references the private firmware tree). The image and
  the extracted trees are **not** committed.

Still open: deploy `start.sh` to `/data/local/` (retiring the old WLAN-reconfigure
bootstrap, now redundant), and the M2.5 flash + unattended cold-start proof (SSH up,
station link intact, isolation intact), done together with UART attached.

## M2.5a — Dropbear baked into the RootFS, flashable OTA built offline

M2.4 staged Dropbear on `/data` and hooked `/etc/rc.local`. M2.5a instead
**bakes Dropbear into the RootFS image** and ships it as a repacked **vendor OTA
package**, so the robot installs it through the stock updater (next section)
rather than a manual `ubiupdatevol`. Built and verified entirely on the Mac;
**no NAND write** — that is the M2.5b gate.

`scripts/x1_build_image.py` takes a **stock** OTA package (from
`x1_firmware_fetch.py`), decrypts `normal_fs`, rebuilds the SquashFS with the
overlay below inside `alpine:3.23` (as root, so the factory ownership uid 121 /
gid 129 is preserved on every untouched file), and repacks the container with
`scripts/x1_firmware_pack.py` — every other section (boot, recovery, model,
MCU/DSP, scripts) is copied **byte-for-byte** from the stock package.

Overlay (and a metadata + per-file-SHA-256 diff proves exactly this set changed):

```text
+ /usr/sbin/dropbearmulti      static aarch64 binary (0:0, 755)
+ /usr/sbin/dropbear           -> dropbearmulti
+ /usr/sbin/dropbearkey        -> dropbearmulti
+ /root/.ssh/authorized_keys   client PUBLIC key (0:0, 600)
+ /etc/rc.d/dropbear.sh        daemon start script (scripts/x1/device/dropbear.sh)
~ /root, /root/.ssh            re-owned 0:0 (Dropbear's strict path check)
~ /etc/shells                  append /bin/sh (root's login shell)
~ /etc/rc.conf                 register dropbear.sh in DAEMONS
```

Design decisions:

- **Autostart via a native `rc.d` daemon.** `dropbear.sh` is added to
  `/etc/rc.conf` `DAEMONS` after the WLAN daemons; `/etc/rc.sysinit` starts it
  on every boot. It self-backgrounds, so the boot daemon loop is never delayed
  while it waits (bounded) for the vendor WLAN stack (M2.3) to give `wlan0` an
  address, then binds Dropbear **to that address only** (off the `wlan1` AP) on
  port 2223, key-only. During development it **always** starts; the planned
  optional-service switch is the `!` prefix on the `rc.conf` entry (a
  `/data/local/ssh.disabled` file is a no-reflash dev kill switch).
- **No bind-mounts.** Because the image now owns `/root` and `/root/.ssh` as
  `0:0` and lists `/bin/sh` in `/etc/shells`, Dropbear's `authorized_keys`
  path/shell checks pass natively — the two RAM bind-mounts M2.2 needed are gone.
- **Only public key material in the image.** The baked `authorized_keys` is the
  client's public key. The **private host key is never shipped**: `dropbear.sh`
  generates an Ed25519 host key on `/data` on first boot if it is absent. No
  secret enters the image or this repository.
- **Same-version reinstall.** The repack stamps a fresh `release_date` in the
  manifest (default: build time) so the vendor USB path does not skip it (see
  next section); `product` and `fw_ver` are unchanged, so the recovery
  product-match check still passes.

The build writes the package and a `build_report.json` (hashes, change set, UBI
fit) **outside** the repository (`~/x1-omni-tools/m2.5` by default). The image
and the firmware are **never** committed.

```bash
make x1-image FILE=<stock-package.bin>     # writes <...>_dropbear.bin + report
```

Verified for the 2.3.9 package: change set is exactly the overlay above and
nothing else; `normal_fs` round-trips out of the packed container unchanged;
every other section is byte-identical to the stock package; the modified
RootFS (≈ 83.7 MiB) fits the static UBI volume (≤ 104,882,176 B).

## How the firmware update is applied (vendor workflow adopted)

We adopt the Ecovacs updater unchanged and only supply our own package. The
flash always runs in the **recovery** system (the running RootFS on `mtd5`
cannot be rewritten while it is mounted as `/`): the normal system sets the
boot flag `boot_mode2` in `sys` (`ubi2_0`) and reboots; U-Boot then boots the
recovery slot (`mtd4`/`mtd6`), which does the write and sets `boot_mode1` back.
On this unit the recovery is the frozen **1.10.9** image. Its
`/usr/bin/fw_upgrade.sh` reads **`/tmp/fw.bin`** and is **UBI-aware**
(`fw_target` extract → `ubiformat -f` `mtd3`, `ubiupdatevol` the rootfs
`ubi4_0` = `mtd5`, and reformat + rewrite `model` on `mtd7`). The legacy
`/etc/rc.d/fw_upgrade.sh` does raw `dd` to the partitions and must **not** be
used on NAND — it would corrupt the UBI layout.

The package reaches `/tmp/fw.bin` **in recovery** by one of:

1. **USB stick on the micro-USB (OTG) port.** The single USB port is OTG
   (`dr_mode = otg`, `hobot,sunrise3-dwc3`), its role switched automatically by
   the ID pin (`extcon`/`linux,extcon-usb-gpio`, `/soc/usb-id`): a plain cable to
   a PC → device mode (ADB); an **OTG adapter** (ID grounded) + USB stick → host
   mode, so the stick enumerates as `sd*`. A `udev` rule then runs
   `/usr/bin/udisk.sh start`; with no `<product>/<product>.sh` on the stick it
   takes `custom_udisk_ota`, which copies the newest file whose name contains
   `zj2102-x3-t10` to `/tmp/fw.bin`, matches `product` against `/etc/fw.manifest`,
   sets `boot_mode2` and reboots. **The stick must stay inserted:** recovery's
   own `udisk.sh` re-copies it to `/tmp/fw.bin`. **No certificate, no signature.**
   **Gotcha:** `custom_udisk_ota` skips a package whose `product`, `fw_ver` AND
   `release_date` all equal the installed ones — hence the `release_date` bump.
   (Hardware caveat: whether the micro-USB supplies VBUS for a bus-powered stick
   or needs a powered OTG hub is unverified on the board.)
2. **Local HTTP OTA server (the vendor network path, kept on-LAN).** See the
   dedicated section below — this is the delivery we prepare for the full image.
3. **SSH staging + UART trigger (no USB, small artifacts).** See below.

### Local HTTP OTA server (prepared; flash is M2.5b)

The full image does not fit on `/data`, so the cleanest "adopt the vendor
workflow" delivery is the vendor's own **network** path: the robot's recovery
`wget`s the package into `/tmp` (tmpfs, 493 MiB) from the OTA server. We stand in
for that server on the hotspot. The contract, reverse-engineered from the
on-device `download_fw_hook_v3.sh` (1.10.9 recovery), is:

```text
GET https://portal-ww.ecouser.net:443/api/ota/products/wukong/class/<model>/firmware/latest.json?ver=<cur>&module=fw0
  -> { "version": <string, MUST differ from installed>, "force": false,
       "fw0": { "size": <int bytes>, "checkSum": "<md5 hex>", "url": "<package url>" } }
GET <fw0.url>   -> the package bytes
```

The robot then checks `md5sum(package) == fw0.checkSum` and that `version`
differs from the installed one (else error 26), and runs the normal recovery
flash. `wget` uses `--no-check-certificate`, so a self-signed cert is fine.
`DOMAIN_NAME` is hardcoded by country (`portal-ww.ecouser.net` outside ZH), and
`model` is the device's `eco_iot.type`.

[`scripts/x1_ota_server.py`](../scripts/x1_ota_server.py) (`make x1-ota-server`)
serves exactly these two requests (any `class/<model>` path), auto-generating a
self-signed cert, computing the package size + md5, and advertising a `version`
that differs from the package's own (`<fw_ver>-db1`). It only serves files — no
device write. Locally verified: the JSON matches the `fw0.size`/`checkSum`/`url`
contract and the served bytes md5-match (`tests/x1/test_ota_server.py`).

```bash
sudo make x1-ota-server            # bind :443 on the hotspot (self-signed cert)
make x1-ota-server ARGS="--port 8443 --host <hotspot-ip> --print-only"  # inspect
```

Two things must be arranged for the robot to use it (both **M2.5b**, with UART):

1. **Reach the Mac — an isolation exception.** The development-LAN isolation
   ([x1_omni_isolation.md](x1_omni_isolation.md)) deliberately drops everything
   the robot LAN *starts* toward the Mac (`block drop in quick on bridge100 all`),
   which is exactly a robot→Mac OTA download. This was confirmed on the unit: with
   the server up on the hotspot, the robot's `wget` SYN to the Mac is blackholed
   (the macOS application firewall is off; the drop is pf/Internet-Sharing). A
   **scoped, temporary** pass rule ahead of the block is required, allowing only
   `proto tcp from <robot> to (bridge100) port <ota>` for the flash window, then
   removing it. This is implemented as
   [`scripts/x1/mac/pf.x1-ota-window.conf`](../scripts/x1/mac/pf.x1-ota-window.conf)
   loaded by [`scripts/x1_ota_window.sh`](../scripts/x1_ota_window.sh)
   (`make x1-ota-window-check` / `-load` / `-unload`): it loads into the anchor
   `com.apple/050.x1-ota-window`, which sorts **before** `100.x1-isolation`, so
   its single `pass quick` (robot → Mac bridge, one TCP port, `keep state`) wins
   before the isolation `block drop`; the isolation anchor is never modified and
   `-unload` removes the hole. The robot address and port come from `x1.env` /
   `X1_OTA_PORT` at load time (`pfctl -D`), so no address is written in the repo.
   `load`/`unload` need `sudo` (run from the user's terminal); this narrow hole
   is a deliberate, reviewed exception to the isolation.
2. **Resolve `portal-ww.ecouser.net` to the server.** On the isolated LAN the
   name does not resolve. Point it at the server by a hosts entry injected in
   recovery (recovery runs `/data/autostart/recovery.sh` if present — we control
   `/data`), e.g. `echo "<hotspot-ip> portal-ww.ecouser.net" >> /etc/hosts`
   before the download, or by a local resolver on the Mac. (A reachability test
   can skip DNS by using the server's raw IP URL.)

The trigger is then the vendor OTA start (`mdsctl fw '{"todo":"ota","act":"start"}'`
after `startAutoOta`), which reboots to recovery and downloads from our server —
still the **M2.5b** gate. The 1.10.9 recovery slot is the fallback.

### SSH transfer (prepared; flash is M2.5b)

`scripts/x1_stage_ota.sh` (`make x1-stage-ota`) transfers the built package to
**`/data/fw.bin`** over the existing SSH link using the verified push
(`x1_push.sh`: path checks, noclobber, remote SHA-256 compare, atomic rename).
`/data` survives the reboot into recovery. This is **transfer only** — the
script never sets a boot flag, reboots, or writes NAND.

> **/data is too small for the full OTA (measured 2026-12-01).** On this unit
> `/data` (`ubi1_0`, mtd8) is 148.9 MiB total with **66.7 MiB free** (79.3 MiB is
> the `/data/recovery/rootfs_ubi0_0.img` U-Boot restore backup). The full OTA is
> ~171 MiB and the modified RootFS alone is ~80 MiB; neither fits, even after
> relocating the 79 MiB backup (→ ~146 MiB). So **the SSH-to-`/data` path suits
> small artifacts, not the full image.** The full vendor OTA is instead best
> delivered to `/tmp` (tmpfs, 493 MiB) **in recovery**, which is exactly what the
> stick and network paths do — the big file never lands on NAND. Use the **OTG
> USB stick** (file on the stick, copied to `/tmp` by recovery's `udisk.sh`) or a
> **local HTTP OTA** (recovery `wget`s to `/tmp`); SSH-to-`/data` stays the way
> to move small files and, after freeing the backup, a RootFS-only experiment.
>
> The verified SSH push itself is confirmed working on the unit (Dropbear on the
> management address port 2223, Ed25519 key-auth, local == remote SHA-256).

```bash
make x1-image                 # build (or reuse) the package
make x1-stage-ota             # push newest *_dropbear.bin -> /data/fw.bin (SSH)
```

The flash itself is the approval-gated **M2.5b** step, run with the **UART**
attached (our Dropbear is in the normal RootFS, **not** in the 1.10.9 recovery,
so recovery has no SSH):

```sh
# normal system: enter recovery
ubi_atomic_update_leb /dev/ubi2_0 -i boot_mode2 -n 0 && sync && reboot
# recovery shell (UART): feed the vendor updater from the staged file
cp /data/fw.bin /tmp/fw.bin && sh /usr/bin/fw_upgrade.sh
```

### M2.5b — flashed and verified on the unit (2026-12-01)

The flash was performed over UART using the **local HTTP OTA server** (the
`/data` route is too small; see above). What was done, and what held:

1. `boot_mode2` set from the normal system (`. /usr/bin/factory_fun;
   mark_recovery_boot_flag`), reboot → the 1.10.9 recovery (its console needs a
   login; the root password comes from `x1.env`).
2. Recovery brought `wlan0` up on its own from the vendor `serv.conf` (M2.3), so
   it reached the Mac through the scoped pf exception and `wget`'d the package to
   `/tmp/fw.bin` by raw IP — `md5sum` matched the server's `checkSum` byte for
   byte.
3. `sh /usr/bin/fw_upgrade.sh` (the **rootfs-only subset**, not the full
   `fw_cut.sh` path — our MCU/DSP are stock, so they are left untouched) reported
   `ota update success`: `fw_target` extracted the sections (its own per-section
   SHA-256 `verify_elem_sum` is the integrity gate, so a corrupt download fails
   closed before any write), then `ubiformat` mtd3, `ubiupdatevol` the rootfs
   (`ubi4_0` = mtd5) and the model (mtd7), set the normal boot flag and rebooted.
   The `/tmp/recovery` `LD_LIBRARY_PATH` reference was harmless (system libs
   still resolved).

Verified over SSH on the rebooted image (fresh boot, nobody logged in):
`fw_ver` 2.3.9; `/usr/sbin/dropbear` + `/etc/rc.d/dropbear.sh` present;
`dropbear.sh` in `rc.conf` `DAEMONS`; `/etc/shells` has `/bin/sh`; `/root` and
`authorized_keys` owned `0:0`; and **Dropbear had started itself on port 2223**
with Ed25519 key-only auth — `start-ssh.sh` was never run that boot, so the
`rc.d` daemon is what started it. The frozen 1.10.9 recovery slot (mtd4/mtd6) is
untouched and remains the fallback.

Cosmetic open item: on the isolated LAN the device clock resets (vendor
`time_sync` has no upstream), so timestamps read 2011 until that is addressed.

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

- **WLAN reconnect after reboot is automatic** (vendor `serv.conf`, M2.3,
  reboot-tested). **Unattended Dropbear start is not yet proven:** its boot hook is
  prepared offline (M2.4) but not flashed, so SSH still has to be started by hand
  (UART or, once WLAN is up, a one-shot run of `start.sh`) until M2.5.
- **Port reconciled to `2223`** for the boot path: the M2.4 boot wrapper
  `start.sh` defaults to and passes `X1_SSH_PORT=2223`. `start-ssh.sh`'s own default
  stays `2222` for standalone manual use, but the boot path never relies on it.
- **WAN isolation is not yet proven** — the effective pf rules contain no block
  rule; isolation currently rests only on Internet Sharing's `lo0` uplink. See
  [x1_omni_isolation.md](x1_omni_isolation.md) (Phase A0) for the method, the
  prepared anchor and the status. It covers the development hotspot only; the
  production IoT WLAN needs its own firewall rule and is out of scope.
- The boot hook targets `/etc/rc.local` only (not `autostart.sh` or `telnetd`) and
  is prepared **offline** (built and verified, M2.4); no RootFS write happens before
  M2.5.

## Next stages

- **M2.3 — done.** WLAN persistence reuses the vendor `serv.conf` (no custom file,
  no bind-mount, `wlan1` untouched); the address-independent `start.sh` boot wrapper
  is written and the port is reconciled to `2223`. Reboot-tested with UART attached.
  (WAN isolation, IPv4 **and** IPv6, is tracked separately as Phase A0 in
  [x1_omni_isolation.md](x1_omni_isolation.md).)
- **M2.4 — prepared offline.** The `/etc/rc.local` change is built into a modified
  SquashFS and verified: metadata + per-file-hash diffs prove only `/etc/rc.local`
  changed, the image (83,177,472 B) fits the static volume (≤ 104,882,176 B), and
  both image hashes are recorded. No NAND write. See the M2.4 section above.
- **M2.5a — done.** Dropbear is baked into the RootFS and the flashable OTA is
  built and verified with `make x1-image` (change set, section byte-identity,
  UBI fit). No NAND write at that stage. See the M2.5a section above.
- **M2.5b — done (flashed on the unit, 2026-12-01).** Delivered through the
  local HTTP OTA server and written by the vendor recovery updater
  (`/usr/bin/fw_upgrade.sh`, rootfs-only subset); the rebooted image auto-starts
  Dropbear on port 2223 with key-only auth. The 1.10.9 recovery slot is intact as
  the fallback. See the M2.5b section above.

### What is left on M2 / open for M3

- **M2.6 — Dropbear as an optional service (switch).** Today it always starts.
  The plan is to gate it behind a toggle wired to Home Assistant: the `rc.d`
  entry already reads a `/data/local/ssh.disabled` kill switch, so the next
  iteration exposes that as an HA switch (and/or the `!` prefix in `rc.conf`),
  and re-flashes to verify the off state. Needs another flash (the pf OTA
  exception is kept loaded for it).
- **Final image — DNS instead of the fixed IP.** The flash used the server's raw
  IP (`https://<mac>:<port>`). The final image / OTA flow should resolve a DNS
  name for the server (hosts entry injected in recovery via
  `/data/autostart/recovery.sh`, or a local resolver), so the delivery does not
  depend on a hardcoded address.
- **Robustness.** Unattended cold-start over several reboots; confirm WAN
  isolation (Phase A0) holds for the flashed image; address the device clock
  reset on the isolated LAN (vendor `time_sync` has no upstream).

- **M3.0 — Valetudo on the X1 (the north-star goal).** The build → serve → flash
  → auto-start pipeline is now proven end to end, so the same `x1_build_image.py`
  overlay mechanism can carry a Valetudo RootFS instead of (or alongside)
  Dropbear. Local Valetudo development and offline tests are tracked separately
  under `Pucciano/Valetudo`; installing it on the robot and any movement or other
  state-changing device test stays gated on stable boot + network persistence,
  each with its own approval.
