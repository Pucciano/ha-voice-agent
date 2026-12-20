# Deebot X1 OMNI rooting

This runbook is **Milestone 1** of taking an Ecovacs Deebot X1 OMNI off the
Ecovacs cloud and under local Home Assistant control: get a `root` shell on the
robot over its 3.3 V UART console, inventory the hardware and firmware
read-only, and make verified firmware backups. It needs **no Ecovacs account
and no internet connection to the robot**, and runs entirely on an Apple
Silicon Mac. It **does not flash anything** — no NAND or UBI write happens in
Milestone 1.

The rooting itself is physical work you do by hand with a serial adapter. This
repository provides the macOS tooling that supports it: `make x1-console`,
`make x1-login`, `make x1-backup` and `make x1-test`, backed by
`scripts/x1_serial.py`, `scripts/x1_uart_login.py`, `scripts/x1_uart_console.sh`
and `scripts/x1_backup_recv.sh` / `scripts/x1_backup_recv.py`.

## Roadmap

The end goal is a fully local vacuum in Home Assistant, so the work is staged:

| Milestone | Scope |
|---|---|
| **M0** | Hardware and network pre-check (this runbook, step 0) |
| **M1** | UART root and verified firmware backup — **this runbook** |
| M2 | Persistent local access: RootFS mod, SSH key, controlled U-Boot flash |
| M3 | Local robot software: the `valetudo-ecovacs-x1` fork, no cloud |
| M4 | Home Assistant: MQTT discovery, vacuum entity, map, room cleaning |
| M5 | Sustained operation and a full offline proof |

A working local backend in M3 is **not** a finished Home Assistant
integration; the MQTT wiring in M4 is a separate step.

The vendor's stock OTA packages (1.8.7 to 2.3.9), the reference for the own
image build, are fetched and verified offline per
[x1_omni_firmware.md](x1_omni_firmware.md).

## Source provenance (read before you wire anything)

The most detailed public root and backup notes were taken on an **X1 Plus**;
the independent **X1 OMNI** observations are `itsjfx`'s (see Sources). The UART
pinout, the serial-number-to-password class token, and the partition / UBI
layout **must be verified on your own OMNI**, never copied across. The only
reliably shared anchor is that **GND sits on the micro-USB side** of the debug
header, and the OMNI debug image may be rotated 180° versus the X1 Plus
diagrams. Every value borrowed from the X1 Plus below is marked *verify on your
OMNI*.

**Confirmed on this device (boot log, 2026-11-26):** Horizon Robotics X3 / Hobot
XJ3, device type `1vxt52`, machine `zj2102-x3-`, firmware ARM 2.3.9 / hardware
0.0.1, U-Boot 2018.09 (2022-03-03), Linux 4.14.74 AArch64 on a quad Cortex-A53 (`hobot,x3-soc`, `Hardware: ECOVACS
X3`), ~1 GiB LPDDR4, a 512 MiB ESMT SPI-NAND with **on-die ECC** (4096-byte
page, 256 B OOB, 256 KiB block), RootFS SquashFS on `/dev/ubiblock0_0` (kernel
`ubi.mtd=5 rootfstype=squashfs`), and the `deboot login:` prompt. The OMNI values below are
now this unit's own — still re-check them against your own `ubinfo -a` before
backing up.

## Scope and safety

In scope: internet isolation, UART identification, root login, read-only
inventory, verified logical firmware backups, a read-only U-Boot reachability
check.

Out of scope and **forbidden in Milestone 1** (any one of these can brick the
robot):

```text
ubiupdatevol   ubiformat   ubimkvol   ubi write
nandwrite      flash_erase
dd of=/dev/mtd...           dd of=/dev/ubi...
```

Nothing in this workflow issues an intentional MTD or UBI write. It still
cannot guarantee the NAND stays byte-for-byte frozen, because the running stock
OS may write its own `/data` volume (`ubi1`) on its own. The only guarantee is:
**we run no flash-write command until root is confirmed and the backups are
verified.**

## Prerequisites

**Adapter (3.3 V logic only — never connect VCC to the robot):**

| Tier | Device | Notes |
|---|---|---|
| Preferred | STLINK-V3SET + MB1440 | built-in 3.3 V Virtual COM Port (VCP); JTAG/SWD unused |
| Alternative | Arduino Nano RP2040 Connect / Due | needs a bidirectional USB-UART bridge sketch |
| Fallback | CP210x / FTDI / CH340 USB-TTL | any 3.3 V TTL adapter |

STLINK-V3SET wiring, from ST UM2448 rev 9, p.25, Table 8. The `T_VCP_*` names
are from the **target's** point of view, not the STLINK's:

```text
MB1440 CN3        meaning              connect to
----------        -------              ----------
Pin 1 T_VCP_TX    STLINK input    <--  Deebot SoC TX
Pin 2 T_VCP_RX    STLINK output   -->  Deebot SoC RX
(CN3 has no GND)
MB1440 CN6 Pin 3  GND             ---  Deebot GND   (or CN4 Pin 3)

3.3 V logic, 115200 baud, 8N1, no flow control.
Do NOT connect VCC / SWD / SWIM / JTAG / Reset.
```

**Software (native on Apple Silicon — no Intel Mac, no Linux VM):**

```bash
brew install minicom squashfs
```

`uv` runs the helper scripts with pinned, throw-away dependencies; nothing is
installed into the system Python.

**Also:** a multimeter (continuity + DC volts), and — only for the firmware
dump — a local network with the internet (WAN) blocked.

## 0. Hardware and network pre-check (M0)

Do this once, before Milestone 1, and keep the notes with the backups
(outside this repository):

- Record the exact model, region and board revision; photograph the debug
  header and the micro-USB area.
- Record the **20-character alphanumeric serial number** from the label under
  the dust bin (it is not a plain decimal number). It is needed for the
  password derivation.
- With the robot off and the adapter TX disconnected, **measure the debug-pad
  voltages** against GND to confirm 3.3 V logic before connecting anything.
- Identify the macOS device for your adapter and note it:

  ```bash
  uv run --no-project --python 3.12 --with pyserial==3.5 \
    python -m serial.tools.list_ports -v
  ```

  The STLINK-V3SET VCP shows USB `VID:PID 0483:374F` and enumerates as
  `/dev/cu.usbmodemXXXX`. The scripts auto-detect it by VID:PID, so you do not
  hard-code the name; `DEVICE=` / `--port` overrides it.
- Confirm the robot has no route to the internet (step 1).

Serial enumeration alone does **not** prove a working UART link — the proof is
a boot log (step 2).

## 1. Isolate the robot from the internet

The robot needs no network at all for the UART login, so it can stay fully
offline until the firmware dump. If it is already joined to Wi-Fi, block its
WAN access with a default-deny rule rather than a DNS blocklist (Ecovacs
endpoints vary by firmware and region):

```text
X1 VLAN / SSID
    +--> Mac / backup host       ALLOW
    +--> local DHCP/DNS          ALLOW (if needed)
    +--> internet / WAN          DROP
    +--> other LAN segments      DROP
```

Confirmed on this unit: the robot was placed on a Mac-hosted isolated subnet
(see step 6) with no uplink, and a ping from the robot to `8.8.8.8` fails —
proving it has no WAN path while the dump host stays reachable.

## 2. Identify the UART

1. Robot off, adapter TX **not** connected yet.
2. With the multimeter in continuity mode, find GND on the debug header against
   the metal shield of the micro-USB connector, and connect it to the adapter
   GND. On the X1 Plus this is the micro-USB-side pin (*verify on your OMNI*).
3. Connect **only** the adapter RX to the suspected SoC TX (passive, receive
   only). Open the console:

   ```bash
   make x1-console                 # auto-detect the STLINK VCP
   make x1-console DEVICE=/dev/cu.usbmodemXXXX
   ```

4. Power the robot on. On the right line you see a 115200 8N1 boot log
   (Horizon `HR-ROM` / U-Boot / Linux 4.14.x) ending at a `login:` prompt.
   Garbage characters mean the baud rate or GND is wrong; a plausible but
   non-Linux stream is probably a secondary MCU TX — try the other candidate,
   still passively.
5. Only once the Linux-console TX is confirmed: power off, then connect the
   adapter TX to the SoC RX.

Console capture is **off by default** because the boot log can print the serial
number. If you must record, `make x1-console LOG=1` writes a capture outside
the repository and warns you; do not record the password-entry phase.

**Using minicom directly** (instead of `make x1-console`):

```bash
ls -l /dev/cu.usbmodem*                         # find the STLINK VCP
minicom -D /dev/cu.usbmodemXXXX -b 115200 -8
```

Serial settings: 115200 baud, 8 data bits, no parity, 1 stop bit, hardware
and software flow control off (check with `minicom -s`). On this setup the
minicom meta key is mapped to `ESC` instead of `Ctrl-A`, so the commands are
`ESC X` (quit), `ESC O` (settings) and `ESC S` (send a file, e.g. YMODEM).
With the default mapping, use `Ctrl-A` in place of `ESC`.

## 3. Derive the root password

Ecovacs derives the root password deterministically from device identity
(CVE-2024-11147). The serial number is a **20-character alphanumeric** string —
verify it against the device label.

- **Preferred — offline, fully local:** `scripts/x1_passwd.py` derives the
  password offline from the serial and model id (the command is below), so the
  workflow stays fully local. It does **not** reuse the X1-Plus class token
  `n4gstt`; its class parameter is validated against a known-good OMNI result.
- **Fallback only:** Dennis Giese's calculator at
  `https://builder.dontvacuum.me/ecopassword.php`, run on a **separate host**
  (never from the robot's network). Note that this **sends the serial number
  to a third-party service**; prefer the offline path.

Store the secrets outside the repository, in a 0600 file next to `ha.env` —
`~/.config/aivi/x1.env` — not in the chat or a commit; they are
device-specific. The derivation helper reads the serial from the same file,
so it need not be typed by hand either:

```bash
# ~/.config/aivi/x1.env  (chmod 600; never committed)
X1_SERIAL=XXXXXXXXXXXXXXXXXXXX     # 20-char serial from the device label
X1_MODEL=x1
X1_ROOT_PASSWORD=                  # the derived password (step 3)
```

```bash
install -m 600 /dev/null ~/.config/aivi/x1.env   # then edit in the values

# Derive the candidate offline; reads X1_SERIAL / X1_MODEL from x1.env:
uv run --no-project --python 3.12 python scripts/x1_passwd.py
```

Paste the result into `X1_ROOT_PASSWORD` in `~/.config/aivi/x1.env`.

## 4. Log in as root

Use the interactive helper (it drives the `login:` / `Password:` prompts, which
matters for passwords containing `+`, `/` or `=` that paste unreliably):

```bash
make x1-login                       # auto-detect the STLINK VCP
make x1-login DEVICE=/dev/cu.usbmodemXXXX
```

The password is resolved from the `X1_ROOT_PASSWORD` environment variable, then
from `~/.config/aivi/x1.env` (override with `X1_ENV=`), and only otherwise from
an interactive `getpass` prompt — never from the command line. With it set in
that file, the login runs unattended and the password never appears in a shell,
a log or the chat. It logs in as `root` and
hands over an interactive serial shell (quit with `Ctrl-]`). No characters echo
while the password is sent — that is normal.

Then run only read-only commands and keep the output (step 5):

```sh
id
whoami
uname -a
cat /proc/cmdline
cat /proc/mtd
cat /etc/fw.manifest 2>/dev/null
mount
df -h
ubinfo -a 2>/dev/null
```

Expect `uid=0(root)`, AArch64 / Linux 4.14.x, a read-only SquashFS root and
UBI/MTD partitions.

## 5. Inventory and role-to-device mapping (mandatory artifact)

Save `/proc/mtd`, `ubinfo -a`, `mount` and the full boot log, then map the
**roles** you will back up to the actual device paths on *your* robot:

Confirmed MTD layout on this X1 OMNI (boot log — re-check with `cat /proc/mtd`):

| MTD | Label | Size |
|---|---|---|
| mtd0 | bootloader | 5 MiB |
| mtd1 | uboot | 3.5 MiB |
| mtd2 | sys | 5 MiB |
| mtd3 | boot | 15 MiB |
| mtd4 | boot_b | 15 MiB |
| mtd5 | system | 110 MiB |
| mtd6 | system_b | 30 MiB |
| mtd7 | model | 150 MiB |
| mtd8 | userdata | 178.5 MiB |

Role-to-device map for the backup, confirmed on this unit with `ubinfo -a`
(sizes are firmware-specific — here firmware ARM 2.3.9; re-read them on your
robot before each dump):

| Role | Device | Type / attach | Size (bytes) |
|---|---|---|---|
| `rootfs` | `/dev/ubi0_0` | UBI static SquashFS; `ubi0` on mtd5 `system` (`ubiblock0_0` is the read-only view) | 83177472 |
| `sysinfo` | `/dev/ubi2_0` | UBI dynamic `sys`; `ubi2` on mtd2 `sys` — serial, device id, MQTT secrets, **sensitive** | 2285568 |
| `bootloader` | `/dev/mtd0` | raw MTD | 5242880 |
| `uboot` | `/dev/mtd1` | raw MTD | 3670016 |

Only paths you confirmed from this inventory go into the backup. The writable
`/data` (`/dev/ubi1_0` on mtd8) and the `model` SquashFS (`/dev/ubi3_0` on
mtd7, mounted read-only at `/model`) are outside the minimal M1 set — `model`
is worth an extra read-only image for a fuller restore. **Four images do not
back up the whole device** (see step 8).

## 6. Wi-Fi provisioning for the dump

A UART root login needs no network, but the firmware dump streams over TCP, so
the robot must be reachable on an isolated LAN. Pick the case that applies:

```text
(a) Robot already has a working Wi-Fi config
      -> reuse that SSID in the isolated VLAN, drop WAN at the firewall.

(b) No Wi-Fi config yet
      -> do NOT assume the normal first-time setup works offline; establish a
         provably-working local provisioning from the root shell first.

(c) No local network possible
      -> the UART transport is NOT implemented in Milestone 1. The firmware
         dump cannot be completed with these tools in that case. (A future,
         sequenced-and-checksummed serial transfer could fill this gap; an
         unchecked base64 console capture is not a verified image.)

(d) Robot runs its own access point (observed here: a built-in AP on a wlanX
    interface with no uplink, the station interface without an IPv4)
      -> that AP is the robot<->dock internal link. Its hostapd config is
         readable as root (SSID, `wpa_passphrase`, no MAC ACL, no
         `ap_isolate`), so the Mac *can* join it, but it is reserved for the
         dock and other owners report it is not meant for setup/transfer.
         Prefer (b) and leave this link untouched.
```

**Used on this unit (case b).** The home Wi-Fi would not admit the robot (even
with the dock powered off), so the dump ran over a Mac-hosted isolated subnet:
macOS Internet Sharing from a dummy adapter bound to the loopback interface —
no real uplink — with the robot joining as a Wi-Fi station. The Mac is the
gateway (`192.0.2.1`), the robot a client (`192.0.2.2`); both ping each other,
the robot cannot reach `8.8.8.8`, so it is provably WAN-free. Use the robot's
address as `ROBOT=` for the dump.

**Rejoining the hotspot by hand.** The hotspot is persisted in the vendor
store, so `wlan0` reconnects on boot (known issue 5 in
[x1_omni_known_issues.md](x1_omni_known_issues.md)). If the robot still comes
up without the network, join it from the UART root shell. `<hotspot-ssid>` and
`<hotspot-psk>` are the values of the Mac hotspot, kept outside this
repository:

```text
wpa_cli -i wlan0
> add_network                         # returns the network id, usually 0
> set_network 0 ssid "<hotspot-ssid>"
> set_network 0 psk "<hotspot-psk>"
> set_network 0 key_mgmt WPA-PSK
> select_network 0
> status                              # expect wpa_state=COMPLETED, ip_address=192.0.2.2
> quit
```

Check the link from both sides:

```bash
# on the robot
ip -4 addr show wlan0
ping -c 3 192.0.2.1
# on the Mac
ifconfig bridge100
ping -c 3 192.0.2.2
```

If macOS has turned Internet Sharing off in the meantime, turn the hotspot on
again first.

## 7. Verified logical firmware backups

**First, a BusyBox `nc` smoke transfer.** The `dd | nc` flow is X1-Plus-proven
but unverified on the OMNI's BusyBox `nc`, so confirm its EOF/exit behaviour
with a small, non-confidential transfer before any real image:

```bash
# On the robot FIRST (it must be listening before the Mac connects):
#   dd if=/dev/zero bs=1M count=1 | nc -l -p 9000
# then on the Mac:
make x1-backup ROBOT=<robot-ip> ROLE=test EXPECT_SIZE=1048576
```

If BusyBox rejects `nc -l -p 9000`, try `nc -l 9000`; if it rejects `bs=1M`,
use `bs=1048576`. Start the robot listener first each time — the receiver gives
up after a short connect timeout.

Then back up each mapped role. `make x1-backup` prints the exact robot-side
command (the size and md5 come from the same device file as the `dd`), connects
to the robot, verifies the received size and md5 against the on-device values,
records a sha256, and only then promotes the image:

```bash
# rootfs (a UBI volume: wc -c reads the real length)
make x1-backup ROBOT=<robot-ip> ROLE=rootfs DEV=/dev/ubi0_0 \
  EXPECT_MD5=<md5-from-robot> EXPECT_SIZE=<bytes-from-robot>
```

On the robot, for a UBI volume:

```sh
md5sum /dev/ubi0_0
wc -c < /dev/ubi0_0
dd if=/dev/ubi0_0 bs=1M | nc -l -p 9000
```

and for an MTD partition:

```sh
md5sum /dev/mtd0
cat /sys/class/mtd/mtd0/size
dd if=/dev/mtd0 bs=1M | nc -l -p 9000
```

Worked sequence for this unit (the robot prints the md5 and size per device;
the `EXPECT_SIZE` values are this unit's under firmware 2.3.9):

```bash
make x1-backup ROBOT=<robot-ip> ROLE=rootfs     DEV=/dev/ubi0_0 \
  EXPECT_SIZE=83177472 EXPECT_MD5=<from-robot>
make x1-backup ROBOT=<robot-ip> ROLE=sysinfo    DEV=/dev/ubi2_0 \
  EXPECT_SIZE=2285568  EXPECT_MD5=<from-robot>
make x1-backup ROBOT=<robot-ip> ROLE=bootloader DEV=/dev/mtd0 \
  EXPECT_SIZE=5242880  EXPECT_MD5=<from-robot>
make x1-backup ROBOT=<robot-ip> ROLE=uboot      DEV=/dev/mtd1 \
  EXPECT_SIZE=3670016  EXPECT_MD5=<from-robot>
```

Back up `rootfs`, `sysinfo`, `bootloader` and `uboot`. Images and the
`SHA256SUMS.txt` manifest land in `${X1_BACKUP_DIR:-$HOME/X1-backup/<date>}`
with mode `0600`, **outside this repository** (the receiver refuses an in-repo
path). A short or interrupted transfer is left as a clearly-invalid `.img.part`
and never becomes a `.img`.

**`sysinfo` is highly sensitive** (serial, device id, MQTT secrets): keep it
encrypted, never upload it, never attach it to an issue.

### Completed on this unit

The dump was taken over the isolated LAN above and captured **more than the
minimal set**:

- **Logical RootFS** — `dd` of `/dev/ubi0_0` (83177472 B). The received sha256
  equals the on-device `sha256sum /dev/ubi0_0` (end-to-end match), and `file`
  reads it as a valid SquashFS 4.0 image. This also proves the
  `dd | nc` -> TCP -> receiver transport is lossless on this unit.
- **Full-chip raw + OOB** — `nanddump --oob` of every MTD partition (mtd0-8).
  Each image is the main area plus OOB (page 4096 + 256 B spare = x17/16), and
  the nine data-only sizes sum to exactly 536870912 B (512 MiB), so nothing is
  truncated. The Mac-side `shasum -c SHA256SUMS.txt` verifies all nine.
- **In-flash restore copy** — a byte-identical `rootfs_ubi0_0.img` also lives
  in `userdata` at `/recovery/`. Loaded from U-Boot (`ubifsload`), its md5 over
  83177472 B equals the Mac master's md5, which matches the on-device
  `/dev/ubi0_0` sha256 — a three-way match. A RootFS restore can therefore run
  from U-Boot alone (`ubi write`), with no network, as the last line before a
  chip-off.

Keep the whole set encrypted and outside the repository. `sys` (mtd2), `model`
(mtd7) and `userdata` (mtd8) are device-specific and sensitive; because
`userdata` is live, a second read may legitimately differ. For the M2-critical
`bootloader` (mtd0) and `uboot` (mtd1) you can optionally re-hash on the robot
(`nanddump --oob /dev/mtdN | sha256sum`) and compare to pin the dump.

## 8. Backup limitations and recovery prerequisites

Know exactly what these images are:

| Tier | Command | What it is |
|---|---|---|
| Logical UBI | `dd /dev/ubiX_Y` | the volume's contents only — **no** NAND OOB, bad-block or metadata |
| Raw MTD | `dd /dev/mtdN` | one partition's main area; plain `dd` omits OOB (use `nanddump --oob` for that) |
| Full physical NAND | per-MTD `nanddump` | **even this is not automatically** a bit-identical whole-chip image — it also needs the NAND-controller/ECC handling, bad-block strategy and dump format documented |

The Milestone 1 set enables a **U-Boot RootFS reflash** in M2, **not** a
bare-metal NAND restore, and recovery hinges on an intact, reachable
bootloader. On this unit `system` (mtd5, 110 MiB) and `system_b` (mtd6, 30 MiB)
are **not** an equal-size A/B pair, so there is no like-for-like RootFS mirror
to fall back on. A full physical OOB image of all nine partitions **has been
captured** on this unit (see step 7) using this NAND's geometry — 512 MiB ESMT
SPI-NAND, 4096-byte page, 256 KiB erase block. `nanddump` is at
`/sbin/nanddump`; a full main + OOB image of one partition is
`nanddump --oob -f <out-file> /dev/mtdN` (use `--omitoob` for the main area
alone; add `--bb=padbad` to keep offsets if bad blocks ever appear — none on
this unit), streamed to the Mac and kept outside the repo like the other
images. `mtdinfo -a` re-confirms the geometry (min I/O
4096, OOB 256, 256 KiB block) and that the four gluebi UBI mirrors (mtd9-12)
match the volume sizes. Crucially the MTD layer reports `ecc_strength=0` /
`ecc_step_size=0` on every NAND partition: the ESMT chip does **on-die ECC**,
so `nanddump` already reads corrected data and the OOB image holds the user
spare, not host parity. The per-partition health counters back this up — across
mtd0-8 `corrected_bits`, `ecc_failures`, `bad_blocks` and `bbt_blocks` all read
0, so every image was a clean read with no correctable or uncorrectable errors
and no bad blocks to map out. That de-risks the chip-off worst case — a SPI-NAND
programmer configured for this ESMT 512 MiB part (4096 B page, 256 B OOB, 256
KiB block, on-die ECC) reads the same bytes as these images. It is still not a
turnkey bare-metal clone (the exact ESMT part ID and any raw-array read would
need the datasheet), but it is the strongest practical backup and fully covers
a U-Boot RootFS recovery.

## 9. U-Boot recovery reachability (read-only)

Before any future flash you must be able to recover. As a read-only check,
confirm you can interrupt the boot and reach the U-Boot prompt, and note the
`bootdelay`. **Run no write command here.** The ability to interrupt at
`bootdelay=0` is not guaranteed on every variant (it failed on one X1 Plus), so
*verify on your OMNI*. This check is optional in Milestone 1 but **mandatory
before any Milestone 2 flash**.

Confirmed on this unit: the boot interrupts to the `Hobot>` prompt (Horizon
U-Boot). From there the UBI/UBIFS stack reads correctly (`ubi part`, `ubi
info`, `ubifsmount`, `ubifsls` — `userdata` reports 256 KiB PEB / 253952-byte
LEB, 0 bad blocks), so the M2 reflash path — `ubi write` into the `rootfs`
volume, checked with `md5sum`/`crc32` in DDR — is available, as are cloud-free
load paths (`tftpboot`/`tput`, USB `ums`/`dfu`/`ufu`, serial `loady`,
`ext4load`/`fatload`). Still to read from `printenv`/`bootargs` before M2: the
exact `bootdelay` and whether `avb`/`avb_verify` is enforced (it would reject a
modified RootFS). Every command run here was read-only.

The serial `loady` path is now proven as an out-of-band restore transport. A
4096-byte test file sent by YMODEM into DDR at `0x20000000` read back the same
md5 as the Mac original (`## Total Size = 0x00001000`, `filesize=1000`), so an
image can reach U-Boot RAM over the UART alone, with no network and independent
of the isolated LAN. Two limits stand: only a 4 KiB payload is proven — the
full 83 MiB RootFS over YMODEM would take roughly two hours at 115200 and is not
yet tested — and no `ubi write` was run, so this confirms the *transport*, not
an end-to-end restore. The transfer also logged `8 retries`; harmless here since
the size and md5 both matched, but the cause is unexplained.

## 10. Confidentiality

Boot logs, console captures and inventory output can all contain the serial
number, device id and secrets. Treat them as confidential: the helpers use
`umask 077`, create directories `0700` and images `0600`, and keep everything
**outside this repository**. Never paste a full UART log or a `sysinfo` image
into a GitHub issue or a bug report — redact first.

## Milestone 1 acceptance criteria

| Criterion | Required | Status (this unit) |
|---|---|---|
| Robot has no WAN access | Yes | Met — cannot reach `8.8.8.8` on the isolated LAN |
| UART signals electrically verified on the actual X1 OMNI | Yes | Met — 115200 8N1 boot log to a root shell |
| Root shell with `uid=0` confirmed | Yes | Met |
| Hardware, firmware, MTD/UBI layout + role-to-device map documented | Yes | Met |
| Original RootFS backed up, size + md5 compared to the device | Yes | Met — `ubi0_0`, sha256 matches the device |
| SYSINFO, bootloader and U-Boot backed up | Yes | Met — in the full-chip OOB set (mtd0-8) |
| Size and hash of each image proven | Yes | Met — sizes sum to 512 MiB; manifest verified |
| Images and logs archived confidentially, outside the repository | Yes | Met — outside the repo, `0600` |
| No active flash-write command executed | Yes | Met |
| U-Boot recovery access proven | Mandatory at the latest before M2 | Met — `Hobot>` prompt reached; `bootdelay`/AVB still to read from `printenv` |
| Locally-running Valetudo instance | Not M1 | n/a |

## Milestone 2 handoff (not covered here)

Persistence comes next: build a modified SquashFS (static AArch64 Dropbear or
Valetudo components), stage it in `/data`, and write it to the `rootfs` UBI
volume **from U-Boot** (`ubiupdatevol` on the active root fails with `EBUSY`),
verifying the hash before and after. Then the X1-specific
`GrahamKowalski/valetudo-ecovacs-x1` fork, then the Home Assistant integration.
None of that happens until Milestone 1 is complete and the backups verify.

## Troubleshooting

| Symptom | Likely cause | Action |
|---|---|---|
| No UART output at all | wrong GND/TX, wrong device path | re-measure GND, stay RX-only, re-check the port |
| Only garbage characters | wrong baud rate or GND | confirm 115200 8N1 and a solid GND |
| Readable but non-Linux text | hit a secondary MCU TX | try the other TX candidate, passively |
| Console hangs after connecting | hardware flow control on in minicom | `Ctrl-A O` -> Serial port setup -> F = No |
| `root` accepted, password rejected | wrong serial/class token, or paste issue | re-check the serial, use `make x1-login` |
| Password characters do not echo | normal terminal behaviour | nothing — keep typing |
| Backup aborts, `.img.part` left behind | short/interrupted transfer | it is intentionally invalid; remove the stale `.img.part`, then re-run the dump |
| `wc -c` / size mismatch on a UBI volume | size read from the wrong source | read `wc -c < <dev>` from the same device as `dd` |
| `ubiupdatevol` returns `EBUSY` | that is the active RootFS | do not force it — that is Milestone 2 via U-Boot |

## Sources

- `GrahamKowalski/ecovacs-x1-research` — root/dump notes (X1 Plus) and the
  deployment runbook.
- `itsjfx/ecovacs-hacking/x1_omni.md` — X1 OMNI UART, serial and RootFS
  observations.
- Dennis Giese, DEF CON 32 "Reverse Engineering and Hacking Ecovacs Robots",
  and the `dontvacuum.me` password calculator.
- ST UM2448, STLINK-V3SET user manual (CN3 / MB1440 pinout).
