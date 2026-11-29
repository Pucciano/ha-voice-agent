#!/usr/bin/env bash
set -euo pipefail

# Push and verify one file to the X1 OMNI over the existing key-only SSH.
# A thin wrapper around scripts/x1_push.py: it resolves the SSH connection
# parameters (X1_SSH_HOST/PORT/USER/KEY) from the environment or a 0600 env
# file outside the repo (default ~/.config/aivi/x1.env, overridable with
# X1_ENV), then runs the Python pusher, which streams to <dest>.part, verifies
# the device-side sha256, and only then promotes atomically. The destination
# must be an absolute path under /data/. See docs/x1_omni_m2.md.
#
#   scripts/x1_push.sh --dest /data/local/bin/dropbearmulti --mode 755 \
#       --local build/dropbear/dropbearmulti
#   X1_SSH_HOST=192.0.2.2 scripts/x1_push.sh --dest /data/local/start.sh \
#       --mode 755 --local scripts/x1/device/start.sh

umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST=""
LOCAL=""
MODE="644"

# Same env -> env file -> default resolution as scripts/x1_ssh.sh.
# shellcheck source=x1_ssh_env.sh
source "${SCRIPT_DIR}/x1_ssh_env.sh"

usage() {
  echo "usage: $(basename "$0") --dest /data/<path> --local <file> \\" >&2
  echo "          [--mode 644] [--host <ip>] [--port ${PORT}] [--user root]" >&2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dest|--local|--mode|--host|--port|--user|--key)
      [[ $# -ge 2 ]] || { echo "missing value for $1" >&2; usage; exit 2; } ;;
  esac
  case "$1" in
    --dest) DEST="$2"; shift 2 ;;
    --local) LOCAL="$2"; shift 2 ;;
    --mode) MODE="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --user) USER_NAME="$2"; shift 2 ;;
    --key) KEY="$2"; KEY_FROM_ARG=1; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ -z "${DEST}" || -z "${LOCAL}" ]]; then
  echo "--dest and --local are required" >&2
  usage
  exit 2
fi
if [[ -z "${HOST}" ]]; then
  echo "no SSH host: set X1_SSH_HOST (env or ${X1_ENV}) or pass --host" >&2
  exit 2
fi
# --key on the command line counts as explicit too.
[[ "${KEY_FROM_ARG:-0}" == "1" ]] && KEY_EXPLICIT=1
KEY_PATH="$(x1_resolve_key)"

echo "Pushing ${LOCAL} -> ${USER_NAME}@${HOST}:${DEST} (mode ${MODE})" >&2

exec uv run --no-project --python 3.12 \
  python "${SCRIPT_DIR}/x1_push.py" \
    --host "${HOST}" --port "${PORT}" --user "${USER_NAME}" --key "${KEY_PATH}" \
    --dest "${DEST}" --local "${LOCAL}" --mode "${MODE}"
