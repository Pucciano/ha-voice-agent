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
#
# Recovery transport: U-Boot can also receive an image into RAM over YMODEM
# with "loady" (e.g. `loady 0x20000000 115200`, verified with `md5sum`). A
# small transfer from macOS through minicom + lsb was confirmed by md5. This
# only loads RAM; it does not write NAND. A full rootfs transfer over YMODEM
# has not been tested. See docs/x1_omni_root.md.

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

# -b baud, -8 eight bits, -o skip modem init (NOT flow control; that stays
# in the minicom config), -D device.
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

echo "Opening ${PORT} at 115200 8N1 (3.3 V UART, no flow control)." >&2
echo "minicom's command key depends on the build/config: Ctrl-A by" >&2
echo "default, ESC on some setups (this unit used ESC). Then:" >&2
echo "  <cmd> O : configuration   <cmd> S : send a file (YMODEM)" >&2
echo "  <cmd> X : quit minicom" >&2
echo "If the console hangs, set Hardware Flow Control: No under" >&2
echo "<cmd> O -> Serial port setup -> F, and Software Flow Control: No." >&2
exec minicom "${MINICOM_ARGS[@]}"
