# Deebot X1 OMNI — stock OTA firmware packages

This runbook collects the vendor's stock OTA firmware for the Ecovacs Deebot
X1 OMNI (`ecovacs.1vxt52`, platform `QJ2077`, module `fw0`) as the offline
reference for building our own RootFS image with Valetudo (M3, see the
roadmap in [x1_omni_root.md](x1_omni_root.md)). It needs **no robot, no
Ecovacs account and no device identifiers**, and it writes **nothing to the
robot**.

The packages are proprietary. They live outside the repository, by default in
`~/x1-omni-backup/ota/x1-omni-firmware` (mode `0700`/`0600`). Only the
tooling, the reference checksums and these notes are committed.

## Quick start

```bash
make x1-firmware          # download/verify all catalogued versions
make x1-firmware-verify   # offline: re-hash the local packages
```

`X1_FIRMWARE_DIR` overrides the output tree. Extra flags go through `ARGS`:

```bash
make x1-firmware ARGS="--version 2.3.9"          # only the installed version
make x1-firmware ARGS="--discover --metadata-only" # ask the OTA API, no download
```

| Flag | Effect |
|---|---|
| *(none)* | Download every catalogued version not yet present and verified |
| `--version X` | Limit to one version (repeatable) |
| `--discover` | Also walk the OTA API update graph for versions missing from the catalog |
| `--metadata-only` | Write `manifest.json` and changelogs, download nothing |
| `--verify` | Offline re-hash of `firmware/` against the catalog, no network |
| `--no-fallback` | Do not try the inferred CDN directories for unknown versions |
| `--import-metadata DIR` | Merge saved API answers (`*.body`), default `~/x1-omni-backup/ota/ota-research` |

The script is [`scripts/x1_firmware_fetch.py`](../scripts/x1_firmware_fetch.py)
(standard library + `curl`, Python 3.9+), tested offline by
`tests/x1/test_firmware_fetch.py` (`make x1-test`).

## Integrity rules

- A package is accepted only if its **size, MD5 and SHA-256** all match the
  catalog. Versions learned only from the API (not yet catalogued) are checked
  against the API's size and MD5.
- Mismatches, and corrupt files found in place, are moved to `quarantine/`,
  never deleted or overwritten silently.
- Downloads are **HTTPS only** (`curl --proto =https --proto-redir =https`).
  The API advertises `http://` CDN links; the same objects are served over
  HTTPS and the script upgrades them.
- Interrupted downloads resume from `*.part` files, one per source URL.
- MD5 is the vendor's and robotinfo's reference checksum, **not a vendor
  signature**. Whether the packages carry a signature of their own is part of
  the format analysis below.

## Output tree

```text
x1-omni-firmware/
├── firmware/       the verified packages (*.bin)
├── metadata/       raw OTA API answers (*.body, *.headers) and queries.json
├── changelogs/     decoded release notes per version
├── quarantine/     rejected files, kept for inspection
├── manifest.json   catalog, sources, every download attempt and its hashes
└── SHA256SUMS      verified packages only
```

`cd x1-omni-firmware && shasum -a 256 -c SHA256SUMS` re-checks the tree with
stock tools.

## OTA API findings (2026-11-30)

The OTA endpoint is still reachable without authentication:

```text
https://portal-{ww,eu}.ecouser.net/api/ota/products/wukong/class/1vxt52/firmware/latest.json
    ?sn=x&ver=<current>&mac=x&plat=QJ2077&module=fw0
```

- `sn` and `mac` are accepted as placeholders; the answer depends only on
  `ver`. No device identity is sent.
- The API returns the **next step of the update path**, not the newest
  version. Both hosts answer identically.
- Answers carry `version`, `force`, `size`, `checkSum` (MD5), a
  base64-encoded `changeLog` and the CDN `url`.
- Versions without an onward step (`2.3.3`, `2.3.9`) and unknown versions
  (`1.0.0`, `1.8.6`) return `404 Not Found`.

Update path as served:

| From | Offered | Forced |
|---|---|---|
| 1.8.7 | 1.9.9 | yes |
| 1.9.3, 1.9.4 | 1.10.9 | yes |
| 1.9.9 | 1.14.7 | no |
| 1.10.9, 1.13.5, 1.14.7 | 2.3.9 | no |
| 2.3.3, 2.3.9 | — (404) | — |

So the API itself only ever hands out four packages (1.9.9, 1.10.9, 1.14.7,
2.3.9). The other five, known from Dennis Giese's
[robotinfo](https://robotinfo.dev/detail_ecovacs.1vxt52_0.html) database, are
still on the CDN under the same directory scheme and were fetched directly.

## Catalog

All nine packages were downloaded on 2026-11-30 and matched the robotinfo
MD5. The full SHA-256 values are in `CATALOG` in the script.

| Version | Size (bytes) | CDN path (`testenv-ww-ota.oss-accelerate.aliyuncs.com/…`) | Via API | MD5 | SHA-256 (prefix) |
|---|---|---|---|---|---|
| 1.8.7 | 131,951,000 | `OTA/T10/zj2102-x3-t10_fw-1.8.7.bin` | no | `d25b0113…ea68` | `3e8afc02…` |
| 1.9.3 | 137,152,952 | `OTA/T10/zj2102-x3-t10_fw-1.9.3.bin` | no | `91b48757…a35d` | `cd365aa0…` |
| 1.9.4 | 137,177,560 | `OTA/T10/zj2102-x3-t10_fw-1.9.4.bin` | no | `597e139f…947e` | `6fc31421…` |
| 1.9.9 | 136,944,136 | `OTA/T10/zj2102-x3-t10_fw-1.9.9.bin` | yes (forced) | `bfb20a5e…cc22` | `afff10cc…` |
| 1.10.9 | 147,896,840 | `OTA/T10/zj2102-x3-t10_fw-1.10.9.bin` | yes (forced) | `194b72df…8205` | `17c8690c…` |
| 1.13.5 | 159,714,296 | `OTA2/zj2102/zj2102-x3-t10_fw-1.13.5.bin` | no | `cebe7bca…5946` | `a3d6db63…` |
| 1.14.7 | 160,096,344 | `OTA2/zj2102/zj2102-x3-t10_fw-1.14.7.bin` | yes | `2c4a03aa…c5dc` | `b9e26e63…` |
| 2.3.3 | 155,362,744 | `OTA2/zj2102/zj2102-x3-t10_zj2216_fw-2.3.3.bin` | no | `4caffb4b…4841` | `e8684ae0…` |
| 2.3.9 | 179,148,216 | `OTA2/zj2216/zj2102-x3-t10_zj2216_fw-2.3.9.bin` | yes | `b799b937…75c8` | `fe744852…` |

Observations:

- **2.3.9 is the version installed on our unit** (see the M1 boot log) and the
  primary reference for the own image.
- 2.3.3 carries the `zj2216` file name but sits in `OTA2/zj2102/`, not in
  `OTA2/zj2216/` like 2.3.9. The catalog stores each verified path explicitly;
  the inferred directories are only a fallback for versions found later.
- Decoded release notes exist for 1.10.9, 1.14.7 and 2.3.9 only (video
  manager and carpet avoidance; mopping modes and YIKO; corner deep cleaning
  and pet-waste avoidance).

## Container format (reverse-engineered 2026-11-30)

A package is **not** a bare image. It is a flat sequence of records placed
back to back, with no outer header, ending exactly at EOF:

```text
01 01 | id (2 bytes) | length (4 bytes, little-endian) | payload[length]
      | trailer (64 bytes, lowercase ASCII hex)
```

[`scripts/x1_firmware_inspect.py`](../scripts/x1_firmware_inspect.py) walks and
prints it (`make x1-firmware-inspect FILE=<path>`). Every package parsed —
all nine — tiles cleanly into **11 records** (= manifest + 10 sections) with no
leftover bytes. The top nibble of the little-endian `id` word is the section
**type**; the rest of the `id` varies per version and is not decoded.

- Each payload is **AES-128-CBC encrypted** (entropy ≈ 8.0, every length a
  multiple of the 16-byte block, PKCS#7 padded — the plaintext is one pad
  block shorter than the ciphertext).
- The 64-byte trailer is **`sha256(header || ciphertext)`** — the SHA-256, as
  lowercase ASCII hex, of the 8-byte record header (`01 01` + id + little-endian
  length) concatenated with the encrypted payload. Confirmed for every section
  of all nine packages (solved 2026-11-30, see Repackaging below).

### Decryption (solved 2026-11-30)

The key and IV for a section are derived **only** from its type and size — no
device identity, no key inside the package:

```text
seed    = KEY_TEMPLATE % (type, hex(size))     # a fixed obfuscation constant
e       = base64(seed)[4 : 4+len(seed)]
h       = sha256(e).hexdigest()
iv      = h[0:16]   key = h[35:51]              # 16 ASCII bytes each → AES-128
```

The constant has `px30` baked in, but that is **not** a platform selector: it is
the same for every device and decrypts the X1 OMNI (platform `x3` / `QJ2077`)
unchanged. `--platform` flags seen in third-party tools are inert.

[`scripts/x1_firmware_decrypt.py`](../scripts/x1_firmware_decrypt.py) reproduces
this (credit: `denysvitali/ecovacs-firmware-tools`, MIT, and
`itsjfx/ecovacs-hacking`) and decrypts with the system `openssl` — no extra
dependency:

```bash
make x1-firmware-decrypt FILE=<pkg.bin>              # list the manifest + sections
make x1-firmware-decrypt FILE=<pkg.bin> OUT=<dir>    # write decrypted sections (outside the repo)
```

The 2.3.9 manifest and sections:

| # | Section | Decrypted size | Magic | Role |
|---|---|---|---|---|
| 0 | `manifest` | 1,919 | JSON | `X1_Pro` / `zj2102-x3-t10`, fw 2.3.9, mcu 1.5.9, station 0.4.3 |
| 1 | `pre_upgrade_script` | 4,530 | `#!/b` | shell |
| 2 | `normal_boot` | 11,796,480 | `UBI#` | kernel/boot UBI image |
| 3 | `normal_fs` | 83,177,472 | `hsqs` | **RootFS** (SquashFS) |
| 4 | `recovery_fs` | 10,833,920 | `hsqs` | recovery SquashFS |
| 5 | `model` | 71,409,664 | `hsqs` | model/AI SquashFS |
| 6 | `mcu` | 91,224 | — | robot MCU firmware |
| 7 | `mcu_station` | 102,804 | — | base-station MCU |
| 8 | `mcu_sl` | 83,068 | — | structured-light sensor MCU (NXP i.MX RT1011) |
| 9 | `dsp_ZH` | 1,645,908 | — | DSP / voice blob |
| 10 | `post_upgrade_script` | 305 | `#!/b` | shell |

Two full filesystems plus a recovery one → 2.3.9 is a **full image, not a
delta**. Section 2 (`normal_boot`) is the same size across all versions.

### RootFS matches our M1 dump — provenance confirmed

The decrypted `normal_fs` is **byte-identical** to our M1 RootFS backup
(`~/x1-omni-backup/recovery/rootfs_ubi0_0.img`, SquashFS, 83,177,472 B,
SHA-256 `1c172f80…cf0f0`). This both validates the decryption and proves the
stock OTA is exactly what runs on our unit, so it is a trustworthy build base.

**Building the image *content* needs no OTA decryption** — the M2.4 SquashFS
pipeline works on the plaintext M1 dump. For *flashing* it, though, the OTA
format is now the better route: a repacked vendor OTA (below) rides the stock
updater instead of a raw volume write. The other decrypted sections (boot,
recovery, model, the MCU/DSP blobs) are the reference for the remaining Valetudo
X1 work.

### Repackaging — the container is fully reproducible (solved 2026-11-30)

Every section re-encrypts **byte-for-byte**: AES-128-CBC with PKCS#7 padding and
the `(type, size)` key/IV above regenerates the exact original ciphertext for
all 11 sections of 2.3.9. With the trailer formula known, a valid package is
rebuildable from plaintext sections **with no signing key** — for each record
emit

```text
header || AES(plaintext) || sha256(header || AES(plaintext))
```

placed back to back to EOF. A self-built OTA that carries our modified
`normal_fs` and the stock everything-else is therefore accepted by the vendor
updater. That opens the **tested vendor flash path** (writes a slot, flips the
boot flag, boot-success verify, recovery fallback) as a lower-risk alternative
to a raw U-Boot `ubi write`. There is **no RSA/signature or dm-verity gate**
anywhere in the container or the on-device update scripts; the only integrity
values are md5 sums of the MCU/DSP blobs, consumed by their own subsystems.

### Section contents (unpacked 2026-12-01)

`unsquashfs` (squashfs-tools, `brew install squashfs`) unpacks the three
SquashFS sections; `normal_boot` is a ready-to-`ubiformat` UBI image
(PEB 256 KiB, VID header at 4 KiB, data at 8 KiB).

| Section | Format | Contents |
|---|---|---|
| `normal_boot` | UBI image, volumes `veeprom` (dynamic, 1 LEB) + `boot` (static, 10 MiB) | `boot` is an Android boot image (header v0, page 2048, name `x3j3`): gzip arm64 kernel 4.14.74, no ramdisk, a 273 KiB second-stage blob (device tree); empty cmdline — U-Boot supplies it |
| `normal_fs` | SquashFS, gzip, 128 KiB blocks, 4050 inodes | the production RootFS (`/install`, `/usr`, `/opt`; vendor stack `medusa`, `mdsctl`, ROS nodes, BPU/OpenCV AI libs) |
| `recovery_fs` | SquashFS, gzip, 785 inodes | minimal recovery system with its own `medusa` config, `fw_upgrade.sh`, `fw_station.sh`, `ota.sh` |
| `model` | SquashFS, **lz4**, 17 inodes | `models.json` (v16.0.0, AI-image collect config) + 15 `net-en*.bin` BPU networks (79 MiB unpacked) |
| `mcu` / `mcu_station` | raw Cortex-M flash image | vector table at offset 0 (initial SP `0x2000xxxx`, reset vector `0x0801xxxx` → STM32/GD32-class flash with a bootloader below) |
| `mcu_sl` | raw Cortex-M flash image | NXP i.MX RT1011 (`MIMXRT1011` FlexIO-camera SDK paths) — the structured-light obstacle sensor |
| `dsp_ZH` | opaque, starts with `0xff` padding | voice DSP image, pushed over SPI by `bddsp_ota_hook.sh`; the update only md5-checks it |

`fw_target` / `fw_tools` (aarch64 ELF in both RootFS) are the on-device
container tools: `-p -S<section>` decrypts one section to stdout and
`verify_elem_sum` checks the per-record SHA-256 trailer (OpenSSL 1.1 AES-CBC +
SHA256 imports). There is no `flash_helper.sh` anywhere — the manifest's
`flash_cmd` is a dead field; `fw_upgrade.sh` does the writes.

### Partition map — every NAND slot traced to an OTA section (2026-12-01)

Comparing the M1 raw dumps (`~/x1-omni-backup/main/mtd*_main.bin`, UBI volumes
extracted per LEB) with the decrypted sections:

| MTD | Name | UBI volume(s) | Byte-identical to | Written by OTA |
|---|---|---|---|---|
| mtd3 | `boot` | `veeprom` + `boot` | 2.3.9 `normal_boot` | yes (`ubiformat -f`) |
| mtd4 | `boot_b` | `veeprom` + `boot` | **1.10.9** `normal_boot` | **no** |
| mtd5 | `system` | `rootfs` (`ubi0_0`) | 2.3.9 `normal_fs` | yes (`ubiupdatevol`) |
| mtd6 | `system_b` | `rootfs` (9.1 MiB) | **1.10.9** `recovery_fs` | **no** |
| mtd7 | `model` | `model` | 2.3.9 `model` | yes (reformat + `ubimkvol 130MiB`) |

So `boot_b`/`system_b` is **not** an A/B copy of the system but a **recovery
slot frozen at the factory image 1.10.9** (2022-03-24): 1.10.9's kernel plus
1.10.9's recovery RootFS, never touched by later OTAs. That also explains the
30 MiB `system_b` — it only ever holds the ~10 MiB recovery SquashFS. The OTA
`recovery_fs` section is used **transiently** (mounted from `/tmp`) and is not
flashed.

### Vendor flash flow (traced 2026-12-01)

Two stages, switched by the boot flag in `sys` (`ubi2_0`, LEB 0:
`boot_mode1` = normal mtd3+mtd5, `boot_mode2` = recovery mtd4+mtd6):

1. **Normal system** — `download_fw_hook_v3.sh` (medusa hook) caches the
   station version, writes `boot_mode2`, queries the OTA API
   (`plat=QJ2077`, `module=fw0`, real `sn`/`mac`) and **reboots into
   recovery**.
2. **Recovery system** — `mount_data.sh` attaches `system` (mtd5) as **`ubi4`**
   (in normal mode it is `ubi0`). The recovery downloads `/tmp/fw.bin`; if no
   update starts within 10 min, `ota.sh` writes `boot_mode1` and reboots back.
   The package's `pre_upgrade_script` mounts the new `recovery_fs` from
   `/tmp/recovery`, rewrites medusa's config to use its tools, extracts the
   blobs and pushes MCU, station, structured-light and DSP over `mdsctl`, then
   runs `/tmp/recovery/usr/bin/fw_upgrade.sh`, which
   - keeps `boot_mode2` set (an interruption lands in recovery again),
   - `ubiformat`s mtd7 and writes `model` into a new static 130 MiB volume,
   - `flash_eraseall` + `ubiformat -f normal_boot.img` on **mtd3**,
   - `ubiupdatevol /dev/ubi4_0 root_fs.img` — the **static rootfs volume on
     mtd5 is replaced in place** (no reformat, so its UBI erase counters stay),
   - on success writes `boot_mode1`, runs `post_upgrade_script` (clears the
     station-skip marker, `sync`) and reboots.

On a failure it records an error code in `/data/log/fw_mark` (33–39) and
reboots — still in recovery mode. In normal boot, `mount_data.sh` clears a
boot counter in a SoC register (`devmem 0xA600020C w 0`) once `/data` is
mounted; U-Boot evidently falls back to recovery when that counter is not
cleared.

The `/usr/bin/fw_upgrade.sh` inside `normal_fs` (and `recovery_fs`'s
`/etc/rc.d/fw_upgrade.sh`) are **legacy** A/B and eMMC paths
(`ubi.mtd=5` → write mtd4/mtd6 …) that the current OTA does not use —
`pre_upgrade_script` redirects medusa's `do_update_hook` to the recovery copy.

**Consequences for M2.5 (own RootFS):**

- A repacked OTA with our `normal_fs` writes exactly mtd5 (plus mtd3/mtd7 with
  stock content) — the same target as a manual `ubiupdatevol` of `ubi0_0`.
- The independent 1.10.9 recovery slot survives every OTA and is the fallback
  if our RootFS fails to boot (boot counter → recovery). It is old: its
  recovery networking/OTA stack is 1.10.9, so recovering from it means
  re-running an OTA (or a stock `ubiupdatevol`) from there.
- The new image must keep `mount_data.sh`'s boot-counter clear, or the unit
  falls back to recovery on every boot.

### Still open

1. Diff consecutive versions per section to see which vendor components the
   Valetudo X1 port depends on (all nine packages decrypt with
   `make x1-firmware-decrypt`).
2. Confirm the U-Boot side of the fallback (boot-counter threshold, how
   `boot_mode1/2` select mtd3+mtd5 vs. mtd4+mtd6) from the `uboot` (mtd1) dump
   or the UART boot log.
3. Identify the `dsp_ZH` format (padding + high entropy; likely vendor
   container) — only needed if the DSP is ever replaced.

Flashing any image stays behind the separate M2.5 approval gate in
[x1_omni_m2.md](x1_omni_m2.md).
