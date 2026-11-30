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
| 8 | `mcu_sl` | 83,068 | — | side-light MCU |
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

### Vendor flash flow (read 2026-11-30)

The decrypted `pre_upgrade_script` drives the update: it extracts `recovery_fs`
with `fw_target -Srecovery_fs`, mounts it, and runs the vendor stack from the
recovery tree (`medusa`, `fw_upgrade.sh`); it then pushes the MCU/station/DSP
blobs over `mdsctl` and finally calls `/usr/bin/fw_upgrade.sh` for the
filesystem sections. `fw_upgrade.sh` erases and `ubiformat`s the **inactive**
A/B slot and flips the boot flag; the post-flash check is a boot-success flag,
not a hash (see [x1_omni_m2.md](x1_omni_m2.md), M2.5). `post_upgrade_script`
only clears a station-OTA skip marker and `sync`s.

### Still open

1. Unpack the SquashFS sections (`unsquashfs`, not yet installed) to inventory
   the boot/recovery/model trees and the MCU/DSP blob formats.
2. Reconcile the full-image flash with the partition sizes: `fw_upgrade.sh`
   writes the **inactive** A/B slot, yet `system_b` (mtd6) is only ~30 MiB while
   `normal_fs` is 79 MiB — determine whether a full OTA reflashes the active
   system from the mounted recovery instead. This fixes the post-flash slot
   state before the repack route is chosen as the M2.5 method.
3. Diff consecutive versions per section to see which vendor components the
   Valetudo X1 port depends on.

Flashing any image stays behind the separate M2.5 approval gate in
[x1_omni_m2.md](x1_omni_m2.md).
