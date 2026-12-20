#!/usr/bin/env bash
# Stage a built X1 OMNI OTA package onto the robot over the existing SSH link.
#
# This is the SSH transfer step of M2.5: it copies our repacked package
# (scripts/x1_build_image.py output) to /data/fw.bin on the robot using the
# verified push (scripts/x1_push.sh: lexical + physical path checks, noclobber,
# remote SHA-256 compare, atomic rename). /data survives a reboot.
#
# It performs the TRANSFER ONLY. It never sets a boot flag, reboots, or writes
# NAND. Flashing is the separate, approval-gated M2.5b step and is run from the
# recovery system with the UART attached (our Dropbear is in the normal RootFS,
# not in the 1.10.9 recovery), using the vendor's UBI-aware tooling. On this
# unit the recovery is the stock 1.10.9 image, whose /usr/bin/fw_upgrade.sh
# reads /tmp/fw.bin and uses ubiformat/ubiupdatevol (NOT the raw-dd legacy
# /etc/rc.d/fw_upgrade.sh, which would corrupt the UBI layout):
#
#     # in recovery, over UART (M2.5b):
#     cp /data/fw.bin /tmp/fw.bin
#     sh /usr/bin/fw_upgrade.sh             # fw_target-extracts + ubiformat mtd3,
#                                           # ubiupdatevol rootfs (ubi4_0), model
#
# All device-specific values come from ~/.config/aivi/x1.env (X1_ENV); nothing
# device-specific is stored in this repository.
#
#   scripts/x1_stage_ota.sh [PACKAGE.bin] [--dest /data/fw.bin] [--dry-run]
#
# With no PACKAGE, the newest *_dropbear.bin in X1_IMAGE_OUT is used.

set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

X1_IMAGE_OUT="${X1_IMAGE_OUT:-${HOME}/x1-omni-tools/m2.5}"
DEST="${X1_OTA_DEST:-/data/fw.bin}"
PACKAGE=""
DRY_RUN=0

usage() {
  echo "usage: $(basename "$0") [PACKAGE.bin] [--dest ${DEST}] [--dry-run]" >&2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dest) DEST="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    --*) echo "unknown argument: $1" >&2; usage; exit 2 ;;
    *) PACKAGE="$1"; shift ;;
  esac
done

# Resolve the package: explicit arg, else the newest built image.
if [[ -z "${PACKAGE}" ]]; then
  PACKAGE="$(ls -t "${X1_IMAGE_OUT}"/*_dropbear.bin 2>/dev/null | head -n 1 || true)"
  [[ -n "${PACKAGE}" ]] ||
    { echo "no *_dropbear.bin in ${X1_IMAGE_OUT}; build one with 'make x1-image'" >&2
      exit 2; }
fi
[[ -f "${PACKAGE}" ]] || { echo "package not found: ${PACKAGE}" >&2; exit 2; }

# The destination must be the vendor's /data firmware path, not somewhere random.
case "${DEST}" in
  /data/*) : ;;
  *) echo "refusing dest outside /data: ${DEST}" >&2; exit 2 ;;
esac

if command -v shasum >/dev/null 2>&1; then
  LOCAL_SHA="$(shasum -a 256 "${PACKAGE}" | cut -d' ' -f1)"
else
  LOCAL_SHA="$(sha256sum "${PACKAGE}" | cut -d' ' -f1)"
fi
SIZE="$(wc -c < "${PACKAGE}" | tr -d ' ')"

echo "package : ${PACKAGE}"
echo "size    : ${SIZE} bytes"
echo "sha256  : ${LOCAL_SHA}"
echo "dest    : ${DEST} (on the robot, over SSH; transfer only, no flash)"

if [[ "${DRY_RUN}" == "1" ]]; then
  echo
  echo "[dry-run] would run:"
  echo "  ${SCRIPT_DIR}/x1_push.sh --dest ${DEST} --local ${PACKAGE} --mode 600"
  exit 0
fi

echo
"${SCRIPT_DIR}/x1_push.sh" --dest "${DEST}" --local "${PACKAGE}" --mode 600

cat >&2 <<EOF

Staged ${DEST} (verified by remote SHA-256).

NEXT (approval-gated M2.5b flash — NOT run by this script; UART attached):
  1. From the normal system, enter recovery:
       ubi_atomic_update_leb /dev/ubi2_0 -i boot_mode2 -n 0 && sync && reboot
  2. In the recovery shell (UART — recovery has no SSH), stage and flash with
     the vendor's UBI-aware updater:
       cp /data/fw.bin /tmp/fw.bin
       sh /usr/bin/fw_upgrade.sh
     It fw_target-extracts the sections and ubiformats mtd3 (boot) +
     ubiupdatevol's the rootfs (ubi4_0 = mtd5) and model (mtd7), then sets the
     normal boot flag and reboots into our image.
  3. The frozen 1.10.9 recovery slot (mtd4/mtd6) is the fallback. Verify SSH,
     the station link and WAN isolation before trusting the image.

  Open (confirm on the unit in M2.5b): /usr/bin/fw_upgrade.sh references
  /tmp/recovery for LD_LIBRARY_PATH; the faithful vendor orchestration mounts it
  first (fw_cut.sh -> pre_upgrade_script). Decide fw_upgrade.sh (rootfs/boot/
  model only) vs. the full fw_cut.sh path (also re-pushes stock MCU/DSP).
EOF
