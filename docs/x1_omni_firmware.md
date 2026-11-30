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
      | sha256 trailer (64 bytes, lowercase ASCII hex)
```

[`scripts/x1_firmware_inspect.py`](../scripts/x1_firmware_inspect.py) walks and
prints it (`make x1-firmware-inspect FILE=<path>`). Every package parsed —
all nine — tiles cleanly into **11 records** with no leftover bytes.

- The payloads are **encrypted**: entropy ≈ 8.0 over every section, no
  SquashFS/UBI/gzip/kernel magic, and the SHA-256 trailer does not match the
  ciphertext, so it is a digest of the *decrypted* payload (recorded, not
  checked, by the inspector).
- Every record length is a multiple of **16** (the AES block size), and the
  RootFS ciphertext is exactly **one 16-byte block larger** than the
  16-aligned plaintext (below) — consistent with an AES block cipher and
  PKCS#7 padding. No key material is in the package.
- The first two records (~2–5 KiB, slightly lower entropy) are a key/index
  block; the record `id` bytes vary per version and per section and are not yet
  decoded. `01 01` is the only fixed magic.

Section map of 2.3.9 (`id`, payload length), largest first:

| id | Length (bytes) | Likely role |
|---|---|---|
| `a53d` | 83,177,488 | **RootFS** (see below) |
| `0533` | 71,409,680 | second large filesystem (userdata/app) |
| `7732` | 11,796,496 | fixed size across **all** versions — kernel/boot/dtb set |
| `0632` | 10,833,936 | — |
| `a531` | 1,645,920 | — |
| `ec34` / `cb35` / `be39` | 102,816 / 91,232 / 83,072 | small blobs (MCU / base-station firmware) |
| `1433` / `7017` | 1,920 / 4,544 | key / index block |
| `0f31` | 320 | footer (signature or manifest) |

### RootFS matches our M1 dump — we already hold it in the clear

- Our M1 RootFS backup
  (`~/x1-omni-backup/recovery/rootfs_ubi0_0.img`) is a **plaintext SquashFS**
  (`hsqs` magic), **83,177,472** bytes, and 16-aligned.
- The 2.3.9 package's largest section (`a53d`) is **83,177,488** bytes =
  plaintext + one PKCS#7 block, entropy 8.0.

So the OTA RootFS is the encrypted form of exactly what we already dumped from
the robot. **Building our own Valetudo image needs no OTA decryption**: the
M2.4 SquashFS pipeline works on the plaintext M1 dump. The OTA packages stay
useful as a per-version reference and as the only source for the *other*
encrypted sections (kernel, MCU, base-station firmware).

### Still open

1. Recover the AES key and mode from the robot's OTA handler in the M1 RootFS
   dump (needs `unsquashfs`/`sasquatch`, not yet installed) to decrypt the
   non-RootFS sections and the small key/index records.
2. Decide whether 2.3.9 is a full image or a delta (the two filesystem-sized
   sections suggest full), and whether the footer (`0f31`, 320 B) is a
   signature or only a manifest.
3. Map the record `id` bytes to partition roles, then diff consecutive versions
   per section to see which vendor components the Valetudo X1 port depends on.

Flashing any image stays behind the separate M2.5 approval gate in
[x1_omni_m2.md](x1_omni_m2.md).
