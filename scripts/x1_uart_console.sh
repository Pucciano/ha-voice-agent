#!/usr/bin/env bash
set -euo pipefail

# Open the Deebot X1 OMNI UART console on the STLINK-V3SET Virtual COM Port
# at 115200 8N1. Capture logging is OFF by default: the boot log and the
# login can print the serial number and other device secrets. Pass --log to
# record, which stores the capture outside the repository and warns about its
# confidential content. See docs/x1_omni_root.md.
#
#   scripts/x1_uart_console.sh                 # auto-detect the port
#   scripts/x1_uart_console.sh --port /dev/cu.usbmodemXXXX
#   scripts/x1_uart_console.sh --log           # record (confidential)

umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

PORT="${DEVICE:-}"
LOG=0

usage() {
  echo "usage: $(basename "$0") [--port <device>] [--log]" >&2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --log) LOG=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

if ! command -v minicom >/dev/null 2>&1; then
  echo "minicom not found. Install it with: brew install minicom" >&2
  echo "Or use pyserial's miniterm (no flow control, no logging):" >&2
  echo "  uv run --no-project --python 3.12 --with pyserial==3.5 \\" >&2
  echo "    python -m serial.tools.miniterm <port> 115200" >&2
  exit 1
fi

if [[ -z "${PORT}" ]]; then
  if ! PORT="$(uv run --no-project --python 3.12 --with pyserial==3.5 \
      python "${SCRIPT_DIR}/x1_serial.py")"; then
    echo "Could not auto-detect the STLINK port. Pass --port or DEVICE." >&2
    echo "List matches with:" >&2
    echo "  uv run --no-project --python 3.12 --with pyserial==3.5 \\" >&2
    echo "    python -m serial.tools.list_ports -v" >&2
    exit 1
  fi
fi

# -b baud, -8 eight bits, -o no modem init, -D device.
MINICOM_ARGS=(-b 115200 -8 -o -D "${PORT}")

if [[ "${LOG}" -eq 1 ]]; then
  CAPTURE_DIR="${X1_BACKUP_DIR:-${HOME}/X1-backup/$(date +%F)}"
  mkdir -p "${CAPTURE_DIR}"
  chmod 700 "${CAPTURE_DIR}"
  CAPTURE_FILE="${CAPTURE_DIR}/console-$(date +%Y%m%dT%H%M%S).log"
  echo "Recording to ${CAPTURE_FILE}" >&2
  echo "WARNING: the capture can contain the serial number and device" >&2
  echo "secrets. Keep it out of the repository and do not share it; do" >&2
  echo "not record the password entry phase." >&2
  MINICOM_ARGS+=(-C "${CAPTURE_FILE}")
fi

echo "Opening ${PORT} at 115200 8N1. Quit minicom with Ctrl-A then X." >&2
echo "If the console hangs, disable hardware flow control:" >&2
echo "  Ctrl-A O -> Serial port setup -> F (Hardware Flow Control: No)." >&2
exec minicom "${MINICOM_ARGS[@]}"
