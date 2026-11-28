#!/usr/bin/env bash
set -euo pipefail

# Receive and verify one X1 OMNI firmware partition over the isolated LAN.
# A thin, friendly wrapper around scripts/x1_backup_recv.py: it prints the
# exact robot-side command, keeps backups outside the repository with tight
# permissions, then runs the Python receiver, which does the real fail-safe
# transfer. The SAME source command feeds both the checksum and the
# transfer, so the two describe the same bytes. Physical NAND is read with
# nanddump (bad-block handling and OOB are explicit); a UBI volume is a
# plain logical read. See docs/x1_omni_root.md.
#
#   scripts/x1_backup_recv.sh --robot 192.0.2.20 --role rootfs \
#       --dev /dev/ubi0_0 --expect-md5 <hash> --expect-size <bytes>
#   scripts/x1_backup_recv.sh --robot 192.0.2.20 --role mtd5_oob \
#       --dev /dev/mtd5 --expect-md5 <hash> --expect-size <bytes>

umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

ROBOT=""
ROLE=""
DEV=""
EXPECT_MD5=""
EXPECT_SHA256=""
EXPECT_SIZE=""
PORT=9000
OUT_DIR="${X1_BACKUP_DIR:-${HOME}/X1-backup/$(date +%F)}"

usage() {
  echo "usage: $(basename "$0") --robot <ip> \\" >&2
  echo "          --role <rootfs|sysinfo|model|bootloader|uboot|" >&2
  echo "                  mtd0_main..mtd8_oob|test> \\" >&2
  echo "          --dev /dev/<device> --expect-size <bytes> \\" >&2
  echo "          [--expect-md5 <hash>] [--expect-sha256 <hash>] \\" >&2
  echo "          [--port ${PORT}] [--out-dir <dir>]" >&2
}

while [[ $# -gt 0 ]]; do
  # Every value-taking option needs an argument; fail cleanly under set -u.
  case "$1" in
    --robot|--role|--dev|--expect-md5|--expect-sha256|--expect-size|\
--port|--out-dir)
      if [[ $# -lt 2 ]]; then
        echo "missing value for $1" >&2
        usage
        exit 2
      fi
      ;;
  esac
  case "$1" in
    --robot) ROBOT="$2"; shift 2 ;;
    --role) ROLE="$2"; shift 2 ;;
    --dev) DEV="$2"; shift 2 ;;
    --expect-md5) EXPECT_MD5="$2"; shift 2 ;;
    --expect-sha256) EXPECT_SHA256="$2"; shift 2 ;;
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

# Pick the read-only source command from the device type. A plain mtdN role
# (or mtdN_oob) takes the full main + OOB image; mtdN_main omits the spare.
# --bb=padbad keeps partition offsets if bad blocks ever appear (this unit
# reports none, so it is a no-op here) -- add it if a dump ever shows bad
# blocks. nanddump flags vary by build; check against docs/x1_omni_root.md.
if [[ "${ROLE}" == "test" ]]; then
  SOURCE="dd if=/dev/zero bs=1M count=1 2>/dev/null"
else
  if [[ -z "${DEV}" ]]; then
    echo "--dev is required for role ${ROLE}" >&2
    exit 2
  fi
  # For an explicit mtdN_* role the device must be the matching /dev/mtdN.
  if [[ "${ROLE}" =~ ^mtd([0-9]+)_(main|oob)$ ]]; then
    want="/dev/mtd${BASH_REMATCH[1]}"
    if [[ "${DEV}" != "${want}" ]]; then
      echo "role ${ROLE} needs --dev ${want}, got ${DEV}" >&2
      exit 2
    fi
  fi
  case "${DEV}" in
    /dev/mtd[0-9]*)
      if [[ "${ROLE}" == *_main ]]; then
        SOURCE="nanddump --omitoob ${DEV}"
      else
        SOURCE="nanddump --oob ${DEV}"
      fi
      ;;
    /dev/ubi*)
      SOURCE="dd if=${DEV} bs=4096 2>/dev/null"
      ;;
    *)
      echo "unsupported device: ${DEV}" >&2
      exit 2
      ;;
  esac
fi

echo "On the robot (isolated LAN, no WAN):" >&2
if [[ "${ROLE}" != "test" ]]; then
  echo "  # checksum the SAME source that will be transferred:" >&2
  echo "  ${SOURCE} | md5sum" >&2
  echo "  ${SOURCE} | sha256sum" >&2
fi
echo "  # then start the sender (it must listen before the Mac connects):" >&2
echo "  ${SOURCE} | nc -l -p ${PORT}" >&2
echo "This receiver then connects to ${ROBOT}:${PORT}." >&2

ARGS=(--robot "${ROBOT}" --role "${ROLE}" --port "${PORT}" --out-dir "${OUT_DIR}")
if [[ -n "${EXPECT_SIZE}" ]]; then
  ARGS+=(--expect-size "${EXPECT_SIZE}")
fi
if [[ -n "${EXPECT_MD5}" ]]; then
  ARGS+=(--expect-md5 "${EXPECT_MD5}")
fi
if [[ -n "${EXPECT_SHA256}" ]]; then
  ARGS+=(--expect-sha256 "${EXPECT_SHA256}")
fi

exec uv run --no-project --python 3.12 \
  python "${SCRIPT_DIR}/x1_backup_recv.py" "${ARGS[@]}"
