#!/usr/bin/env bash
set -euo pipefail

# Receive and verify one X1 OMNI firmware partition over the isolated LAN.
# A thin, friendly wrapper around scripts/x1_backup_recv.py: it prints the
# exact command to run on the robot (size, md5 and the dd | nc transfer),
# keeps backups outside the repository with tight permissions, and then runs
# the Python receiver, which does the real fail-safe transfer. See
# docs/x1_omni_root.md.
#
#   scripts/x1_backup_recv.sh --robot 192.0.2.20 --role rootfs \
#       --dev /dev/ubi0_0 --expect-md5 <hash> --expect-size <bytes>

umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

ROBOT=""
ROLE=""
DEV=""
EXPECT_MD5=""
EXPECT_SIZE=""
PORT=9000
OUT_DIR="${X1_BACKUP_DIR:-${HOME}/X1-backup/$(date +%F)}"

usage() {
  echo "usage: $(basename "$0") --robot <ip> \\" >&2
  echo "          --role <rootfs|sysinfo|bootloader|uboot|test> \\" >&2
  echo "          --dev /dev/<device> --expect-md5 <hash> \\" >&2
  echo "          --expect-size <bytes> [--port ${PORT}] [--out-dir <dir>]" >&2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --robot) ROBOT="$2"; shift 2 ;;
    --role) ROLE="$2"; shift 2 ;;
    --dev) DEV="$2"; shift 2 ;;
    --expect-md5) EXPECT_MD5="$2"; shift 2 ;;
    --expect-size) EXPECT_SIZE="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --out-dir) OUT_DIR="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ -z "${ROBOT}" || -z "${ROLE}" ]]; then
  echo "--robot and --role are required" >&2
  usage
  exit 2
fi

# Print the matching robot-side command so size and md5 come from the same
# device file as the dd transfer. ubi* are character devices (wc -c reads the
# real length); mtd* expose their size in sysfs.
echo "On the robot (isolated LAN, no WAN), run:" >&2
if [[ "${ROLE}" == "test" ]]; then
  echo "  dd if=/dev/zero bs=1M count=1 | nc -l -p ${PORT}   # smoke test" >&2
else
  if [[ -z "${DEV}" ]]; then
    echo "--dev is required for role ${ROLE}" >&2
    exit 2
  fi
  case "${DEV}" in
    /dev/mtd*)
      MTD="$(basename "${DEV}")"
      echo "  md5sum ${DEV}; cat /sys/class/mtd/${MTD}/size;" >&2
      echo "  dd if=${DEV} bs=1M | nc -l -p ${PORT}" >&2
      ;;
    *)
      echo "  md5sum ${DEV}; wc -c < ${DEV};" >&2
      echo "  dd if=${DEV} bs=1M | nc -l -p ${PORT}" >&2
      ;;
  esac
fi
echo "Then this receiver connects to ${ROBOT}:${PORT}." >&2

ARGS=(--robot "${ROBOT}" --role "${ROLE}" --port "${PORT}" --out-dir "${OUT_DIR}")
if [[ -n "${EXPECT_SIZE}" ]]; then
  ARGS+=(--expect-size "${EXPECT_SIZE}")
fi
if [[ -n "${EXPECT_MD5}" ]]; then
  ARGS+=(--expect-md5 "${EXPECT_MD5}")
fi

exec uv run --no-project --python 3.12 \
  python "${SCRIPT_DIR}/x1_backup_recv.py" "${ARGS[@]}"
